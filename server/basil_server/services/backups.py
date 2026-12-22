"""Backups: the database and its files in one zip, restoring one, and making them on a schedule.

A backup is a zip with
	grocy.db             a consistent copy of the database, taken with SQLite's online backup API while the
	                     server keeps running
	storage/...          the pictures and files (product and recipe pictures, custom field files), without
	                     the downscaled copies the server makes again when asked
	basil-backup.json    what made it and when: {"format", "server_version", "created", "latest_migration"}
basil-settings.json is left out: it holds the server's own secrets (the Gemini key, the MQTT password, the
cloud target's credentials), which shouldn't travel with every copy, and settings aren't data. The database
does hold API keys and password hashes, so a backup should be kept as private as the server.

Restoring takes a zip like that, a zip of a folder with grocy.db in it (such as a saved before-restore copy),
or a bare grocy.db, from Basil or from grocy. It's checked (an SQLite database with grocy's tables, that passes
its integrity check, from this server's migrations or older ones), migrated on the side, and only then put in
place: what's there is saved to backups/before-restore-<time>/ first, and the restored database is copied
into the live file with SQLite's backup API, so requests already running finish on the old data and the next
ones read the new; nothing has to restart. The pictures and files are swapped when the backup has them.

On a schedule (daily or weekly at a time, in basil-settings.json under "backup"), the server saves a backup
in the data folder's backups/ as basil-backup-<time>.zip, keeps the last N, and copies it to the cloud target
if one is set (services/backup_targets.py). How the last one went is kept under "backup_status".
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import zipfile
from pathlib import Path, PurePosixPath

from ..config import VERSION
from ..db import MIGRATIONS_DIR, PHP_MIGRATIONS, migrate
from ..errors import GrocyError
from . import backup_targets, sessions

log = logging.getLogger('basil_server')

MANIFEST = 'basil-backup.json'
FORMAT = 1
SAVED = re.compile(r'^basil-backup-\d{8}-\d{6}\.zip$')  # the ones the schedule makes, and prunes
NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$')
# The tables every grocy database has: anything else isn't one
REQUIRED_TABLES = ('migrations', 'products', 'stock', 'locations', 'quantity_units', 'users')
# Pictures, already compressed: stored in the zip as they are
STORED_SUFFIXES = {'.jpg', '.jpeg', '.png', '.webp', '.gif', '.heic', '.zip', '.pdf', '.mp4'}
SCHEDULES = {'off': 0, 'daily': 1, 'weekly': 7}
MAX_KEEP = 365
CHECK_EVERY_SECONDS = 60

# One backup or restore at a time
_lock = threading.Lock()
_wake = threading.Event()
_thread: threading.Thread | None = None


def _now() -> dt.datetime:
	return dt.datetime.now()


def _stamp(t: dt.datetime | None = None) -> str:
	return (t or _now()).strftime('%Y%m%d-%H%M%S')


def _fmt(t: dt.datetime) -> str:
	return t.strftime('%Y-%m-%d %H:%M:%S')


def backup_dir(config) -> Path:
	return config.data_dir / 'backups'


def known_migrations() -> set[int]:
	return {int(f.stem) for f in MIGRATIONS_DIR.glob('*.sql')} | set(PHP_MIGRATIONS)


def _work_dir(config, name: str) -> Path:
	"""A fresh folder in the data folder (the same disk, so moves are renames), for one job's files."""
	path = config.data_dir / f'.{name}-{_stamp()}-{os.getpid()}-{threading.get_ident()}'
	shutil.rmtree(path, ignore_errors=True)
	path.mkdir(parents=True)
	return path


# ------------------------------------------------------------------ making one

def copy_database(src: Path, dst: Path):
	"""A consistent copy of a database that may be in use, with SQLite's backup API."""
	source = sqlite3.connect(str(src), timeout=30)
	target = sqlite3.connect(str(dst))
	try:
		source.backup(target)
	finally:
		target.close()
		source.close()


def _storage_files(storage: Path):
	"""(path, name in the zip) for each file under storage, without the downscaled copies."""
	if not storage.is_dir():
		return
	for root, dirs, names in os.walk(storage):
		dirs.sort()
		for name in sorted(names):
			if '__downscaledto' in name:
				continue
			path = Path(root) / name
			if path.is_file() and not path.is_symlink():
				yield path, 'storage/' + path.relative_to(storage).as_posix()


def _latest_migration(db_file: Path) -> int | None:
	conn = sqlite3.connect(str(db_file))
	try:
		return conn.execute('SELECT MAX(migration) FROM migrations').fetchone()[0]
	finally:
		conn.close()


def write_zip(db_file: Path, storage: Path, dest: Path, created: dt.datetime | None = None) -> dict:
	"""Zips a database file that isn't in use (a copy) and a storage folder into dest."""
	files = 0
	with zipfile.ZipFile(dest, 'w', compression=zipfile.ZIP_DEFLATED, allowZip64=True) as z:
		manifest = {'format': FORMAT, 'server_version': VERSION, 'created': _fmt(created or _now()),
			'latest_migration': _latest_migration(db_file)}
		z.writestr(MANIFEST, json.dumps(manifest, indent=2) + '\n')
		z.write(db_file, 'grocy.db')
		for path, arcname in _storage_files(storage):
			stored = path.suffix.lower() in STORED_SUFFIXES
			z.write(path, arcname, compress_type=zipfile.ZIP_STORED if stored else zipfile.ZIP_DEFLATED)
			files += 1
	return {'size': dest.stat().st_size, 'files': files}


def make(config, dest: Path) -> dict:
	"""A backup of the live database and files, in dest."""
	work = _work_dir(config, 'backup')
	try:
		snapshot = work / 'grocy.db'
		copy_database(config.db_path, snapshot)
		return write_zip(snapshot, config.storage_path, dest)
	finally:
		shutil.rmtree(work, ignore_errors=True)


def export(config) -> Path:
	"""A backup of everything as a temporary zip, for downloading. The caller deletes it."""
	backup_dir(config).mkdir(parents=True, exist_ok=True)
	fd, name = tempfile.mkstemp(prefix='.export-', suffix='.zip', dir=backup_dir(config))
	os.close(fd)
	dest = Path(name)
	try:
		make(config, dest)
	except BaseException:
		dest.unlink(missing_ok=True)
		raise
	return dest


def saved(config) -> list[dict]:
	"""The backups in the data folder's backups/: zips, and folders such as before-restore-<time>."""
	out = []
	folder = backup_dir(config)
	if not folder.is_dir():
		return out
	for entry in folder.iterdir():
		if entry.name.startswith('.') or not NAME.match(entry.name):
			continue
		if entry.is_dir():
			if not (entry / 'grocy.db').is_file():
				continue
			size = sum(p.stat().st_size for p in entry.rglob('*') if p.is_file())
		elif entry.suffix == '.zip':
			size = entry.stat().st_size
		else:
			continue
		out.append({'name': entry.name, 'created': _fmt(dt.datetime.fromtimestamp(entry.stat().st_mtime)), 'size': size,
			'kind': 'folder' if entry.is_dir() else 'zip', 'scheduled': bool(SAVED.match(entry.name))})
	out.sort(key=lambda b: b['created'], reverse=True)
	return out


def saved_path(config, name: str) -> Path:
	"""One of the saved backups, by name."""
	if not NAME.match(name or '') or name.startswith('.'):
		raise GrocyError('No such backup', 404)
	path = backup_dir(config) / name
	if not ((path.is_dir() and (path / 'grocy.db').is_file()) or (path.is_file() and path.suffix == '.zip')):
		raise GrocyError('No such backup', 404)
	return path


def download(config, name: str) -> tuple[Path, bool]:
	"""(a zip of a saved backup, whether it's a temporary one the caller deletes)."""
	path = saved_path(config, name)
	if path.is_file():
		return path, False
	fd, tmp = tempfile.mkstemp(prefix='.export-', suffix='.zip', dir=backup_dir(config))
	os.close(fd)
	try:
		write_zip(path / 'grocy.db', path / 'storage', Path(tmp), dt.datetime.fromtimestamp(path.stat().st_mtime))
	except BaseException:
		Path(tmp).unlink(missing_ok=True)
		raise
	return Path(tmp), True


# ------------------------------------------------------------------ restoring one

class _Staged:
	"""The config, pointed at the database being restored (to migrate it on the side)."""

	def __init__(self, config, db_path: Path):
		self.data_dir = db_path.parent
		self.db_path = db_path
		self.storage_path = db_path.parent / 'storage'
		self._config = config

	def __getitem__(self, key):
		return self._config[key]


def _safe_member(name: str) -> PurePosixPath | None:
	if '\\' in name or name.startswith('/') or '\x00' in name:
		return None
	path = PurePosixPath(name)
	if any(part in ('', '.', '..') for part in path.parts) or (path.parts and ':' in path.parts[0]):
		return None
	return path


def _unzip(upload: Path, staging: Path) -> bool:
	"""grocy.db and storage/ from a backup zip into staging. Returns whether it had a storage folder.
	The zip may have them at its top or in one folder (a zipped before-restore copy)."""
	with zipfile.ZipFile(upload) as z:
		members = [(m, _safe_member(m.filename)) for m in z.infolist() if not m.is_dir()]
		dbs = [p for _, p in members if p is not None and p.name == 'grocy.db']
		if not dbs:
			raise GrocyError('This zip has no grocy.db in it, so it isn\'t a Basil backup')
		root = min(dbs, key=lambda p: len(p.parts)).parent
		total = sum(m.file_size for m, p in members if p is not None)
		free = shutil.disk_usage(staging).free
		if total > free:
			raise GrocyError(f'Not enough disk space to restore this backup: it needs {total // 2**20} MB and '
				f'{free // 2**20} MB are free')
		had_storage = False
		for member, path in members:
			if path is None:
				continue
			try:
				rel = path.relative_to(root)
			except ValueError:
				continue
			if rel.as_posix() == 'grocy.db':
				target = staging / 'grocy.db'
			elif rel.parts[0] == 'storage' and len(rel.parts) > 1:
				target = staging.joinpath(*rel.parts)
				had_storage = True
			else:
				continue
			target.parent.mkdir(parents=True, exist_ok=True)
			with z.open(member) as src, open(target, 'wb') as dst:
				shutil.copyfileobj(src, dst, 1 << 20)
	return had_storage


def _is_sqlite(path: Path) -> bool:
	with open(path, 'rb') as f:
		return f.read(16) == b'SQLite format 3\x00'


def check(db_file: Path):
	"""Refuses a file that isn't a grocy database this server can take."""
	if not _is_sqlite(db_file):
		raise GrocyError("grocy.db in this backup isn't an SQLite database")
	conn = sqlite3.connect(f'file:{db_file}?mode=ro', uri=True)
	try:
		try:
			tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
			result = conn.execute('PRAGMA quick_check').fetchone()[0]
		except sqlite3.DatabaseError as ex:
			raise GrocyError(f"This backup's database can't be read: {ex}")
		missing = [t for t in REQUIRED_TABLES if t not in tables]
		if missing:
			raise GrocyError("This isn't a Basil or grocy database: it has no " + ', '.join(missing) + ' table'
				+ ('s' if len(missing) > 1 else ''))
		if result != 'ok':
			raise GrocyError(f"This backup's database is damaged: {result}")
		done = {r[0] for r in conn.execute('SELECT migration FROM migrations')}
	finally:
		conn.close()
	newer = sorted(done - known_migrations())
	if newer:
		raise GrocyError(f'This backup is from a newer Basil Server (it has migration {newer[-1]}, which this '
			f'server, {VERSION}, doesn\'t know). Update the server, then restore it.')


def _match_page_size(staged: Path, live: Path):
	"""SQLite copies a database into one in WAL mode only when their page sizes match."""
	if not live.exists():
		return
	conn = sqlite3.connect(str(live), timeout=30)
	try:
		size = conn.execute('PRAGMA page_size').fetchone()[0]
	finally:
		conn.close()
	conn = sqlite3.connect(str(staged), isolation_level=None)
	try:
		if conn.execute('PRAGMA page_size').fetchone()[0] != size:
			conn.execute('PRAGMA journal_mode = DELETE')
			conn.execute(f'PRAGMA page_size = {int(size)}')
			conn.execute('VACUUM')
	finally:
		conn.close()


def _keep_session(db_file: Path, username: str | None, token: str | None):
	"""Keeps the admin who restores signed in: their session goes in the restored database, for the user
	with their name there (when it has one)."""
	if not username or not token:
		return
	from ..db import Database
	db = Database(db_file)
	try:
		if sessions.user_for_token(db, token) is not None:
			return
		user = db.one('SELECT id FROM users WHERE username = ?', [username])
		if user is None:
			return
		now = _now()
		db.insert('sessions', {'user_id': user['id'], 'token_type': sessions.TOKEN_TYPE_ACCESS,
			'token_hash': sessions._hash(token), 'expires': _fmt(now + sessions.LIFETIME), 'last_used': _fmt(now),
			'client_info': 'Kept through a restore'})
	finally:
		db.close()


def _counts(db_file: Path) -> dict:
	conn = sqlite3.connect(str(db_file))
	try:
		return {t: conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
			for t in ('products', 'stock', 'shopping_list', 'recipes', 'users')}
	finally:
		conn.close()


def restore(config, source: Path, username: str | None = None, token: str | None = None) -> dict:
	"""Replaces the database (and files, when the backup has them) with a backup: an uploaded zip or grocy.db,
	or a saved backup's zip or folder. The data there now is saved to backups/before-restore-<time>/ first."""
	if not _lock.acquire(timeout=5):
		raise GrocyError('A backup or restore is already running. Try again when it\'s done.', 409)
	try:
		staging = _work_dir(config, 'restore')
		try:
			staged = staging / 'grocy.db'
			if source.is_dir():
				shutil.copy2(source / 'grocy.db', staged)
				has_storage = (source / 'storage').is_dir()
				if has_storage:
					shutil.copytree(source / 'storage', staging / 'storage', symlinks=False)
			elif zipfile.is_zipfile(source):
				has_storage = _unzip(source, staging)
			elif _is_sqlite(source):
				shutil.copyfile(source, staged)
				has_storage = False
			else:
				raise GrocyError('This isn\'t a backup: choose a .zip from Export or a grocy.db')
			for suffix in ('-wal', '-shm', '-journal'):
				staging.joinpath('grocy.db' + suffix).unlink(missing_ok=True)

			check(staged)
			try:
				applied = migrate(_Staged(config, staged))
			except Exception as ex:  # noqa: BLE001 - say what went wrong; the live data is untouched
				log.exception('Migrating a backup being restored failed')
				raise GrocyError(f'This backup couldn\'t be brought up to date: {ex}')
			conn = sqlite3.connect(str(staged))
			try:
				result = conn.execute('PRAGMA integrity_check').fetchone()[0]
				conn.execute('SELECT COUNT(*) FROM stock_current').fetchone()  # the views grocy's API needs work
				users = conn.execute('SELECT COUNT(*) FROM users').fetchone()[0]
			finally:
				conn.close()
			if result != 'ok':
				raise GrocyError(f'The restored database failed its integrity check: {result}')
			if not users:
				raise GrocyError('This backup has no users, so no one could sign in to it')
			_keep_session(staged, username, token)
			_match_page_size(staged, config.db_path)

			# Save what's there now, then put the backup in place
			backup_dir(config).mkdir(parents=True, exist_ok=True)
			base = f'before-restore-{_stamp()}'
			safety = backup_dir(config) / base
			n = 1
			while safety.exists():  # two restores in one second
				n += 1
				safety = backup_dir(config) / f'{base}-{n}'
			safety.mkdir()
			copy_database(config.db_path, safety / 'grocy.db')
			source_conn = sqlite3.connect(str(staged))
			live = sqlite3.connect(str(config.db_path), timeout=30)
			try:
				source_conn.backup(live)
			finally:
				live.close()
				source_conn.close()
			if has_storage:
				if config.storage_path.exists():
					shutil.move(str(config.storage_path), str(safety / 'storage'))
				shutil.move(str(staging / 'storage'), str(config.storage_path))
			elif config.storage_path.exists():
				# Keep a copy beside the database it belongs with; the files stay in use
				shutil.copytree(config.storage_path, safety / 'storage', ignore=shutil.ignore_patterns('*__downscaledto*'))
			config.storage_path.mkdir(parents=True, exist_ok=True)
		finally:
			shutil.rmtree(staging, ignore_errors=True)
	finally:
		_lock.release()

	notes = [f'What was here before is saved as {safety.name} in the data folder\'s backups folder.']
	if not has_storage:
		notes.append('The backup had no pictures or files, so the ones already here were kept.')
	if applied:
		notes.append(f'The backup was brought up to date ({applied} migration{"s" if applied != 1 else ""}).')
	log.info('Restored a backup; the earlier data is in %s', safety)
	return {'restored': True, 'before_restore': safety.name, 'files_restored': has_storage, 'migrations_applied': applied,
		'counts': _counts(config.db_path), 'notes': notes}


def upload_file(config) -> Path:
	"""A new, empty temporary file in backups/ for an upload (the caller deletes it)."""
	backup_dir(config).mkdir(parents=True, exist_ok=True)
	fd, name = tempfile.mkstemp(prefix='.upload-', dir=backup_dir(config))
	os.close(fd)
	return Path(name)


# ------------------------------------------------------------------ the schedule

def schedule(config) -> dict:
	raw = config.server_settings().get('backup')
	raw = raw if isinstance(raw, dict) else {}
	return {
		'schedule': raw.get('schedule') if raw.get('schedule') in SCHEDULES else 'off',
		'at': raw.get('at') if isinstance(raw.get('at'), str) and re.match(r'^\d\d:\d\d$', raw['at']) else '03:00',
		'keep': int(raw.get('keep') or 7),
		'since': raw.get('since'),
	}


def status(config) -> dict | None:
	s = config.server_settings().get('backup_status')
	return s if isinstance(s, dict) else None


def clean_schedule(body: dict, current: dict) -> dict:
	sched = body.get('schedule', current['schedule'])
	if sched not in SCHEDULES:
		raise GrocyError('schedule must be off, daily or weekly')
	at = str(body.get('at', current['at']) or '03:00').strip()
	m = re.match(r'^(\d{1,2}):(\d\d)$', at)
	if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
		raise GrocyError('at must be a time like 03:00')
	at = f'{int(m.group(1)):02d}:{m.group(2)}'
	try:
		keep = int(body.get('keep', current['keep']))
	except (TypeError, ValueError):
		raise GrocyError('keep must be a number')
	if not 1 <= keep <= MAX_KEEP:
		raise GrocyError(f'keep must be between 1 and {MAX_KEEP}')
	since = current.get('since')
	if sched != current['schedule'] or at != current['at'] or not since:
		since = _fmt(_now())  # the schedule counts from when it was set
	return {'schedule': sched, 'at': at, 'keep': keep, 'since': since if sched != 'off' else None}


def _parse(value) -> dt.datetime | None:
	try:
		return dt.datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
	except (TypeError, ValueError):
		return None


def next_run(sched: dict, last: dict | None) -> dt.datetime | None:
	"""When the next scheduled backup is due: at the time of day, a day (or a week) after the last scheduled
	one, or the first time it comes round after the schedule was set. A server that was off then makes it as
	soon as it's back."""
	every = SCHEDULES.get(sched['schedule'], 0)
	if not every:
		return None
	hour, minute = (int(x) for x in sched['at'].split(':'))
	previous = _parse((last or {}).get('scheduled_at'))
	since = _parse(sched.get('since')) or _now()
	if previous and previous >= since:
		day = previous.date() + dt.timedelta(days=every)
		return dt.datetime.combine(day, dt.time(hour, minute))
	first = dt.datetime.combine(since.date(), dt.time(hour, minute))
	return first if first > since else first + dt.timedelta(days=1)


def _prune(config, keep: int) -> list[str]:
	names = sorted((p.name for p in backup_dir(config).glob('basil-backup-*.zip') if SAVED.match(p.name)), reverse=True)
	removed = names[keep:]
	for name in removed:
		(backup_dir(config) / name).unlink(missing_ok=True)
	return removed


def run(config, scheduled: bool = False) -> dict:
	"""Saves a backup in backups/, keeps the last N, and copies it to the cloud target if there is one. Records
	how it went (backup_status) and returns that."""
	if not _lock.acquire(timeout=5 if not scheduled else 600):
		raise GrocyError('A backup or restore is already running. Try again when it\'s done.', 409)
	started = _now()
	result: dict = {'at': _fmt(started), 'ok': False, 'scheduled': scheduled}
	try:
		sched = schedule(config)
		folder = backup_dir(config)
		folder.mkdir(parents=True, exist_ok=True)
		name = f'basil-backup-{_stamp(started)}.zip'
		dest = folder / name
		tmp = folder / ('.' + name + '.tmp')
		try:
			info = make(config, tmp)
			os.replace(tmp, dest)
		except Exception as ex:  # noqa: BLE001 - recorded for the admin page
			tmp.unlink(missing_ok=True)
			log.exception('Backup failed')
			result['message'] = f'The backup failed: {ex}'
		else:
			result.update({'ok': True, 'file': name, 'size': info['size'], 'files': info['files']})
			_prune(config, sched['keep'])
			target = backup_targets.from_settings(config)
			if target is not None:
				try:
					target.upload(dest, name)
					removed = target.prune('basil-backup-', sched['keep'])
					result['cloud'] = {'ok': True, 'target': target.label, 'removed': len(removed)}
				except GrocyError as ex:
					result['cloud'] = {'ok': False, 'target': target.label, 'message': ex.message}
					result['ok'] = False
					result['message'] = f'Saved here, but not copied to {target.label}: {ex.message}'
				except Exception as ex:  # noqa: BLE001
					log.exception('Copying the backup to %s failed', target.label)
					result['cloud'] = {'ok': False, 'target': target.label, 'message': str(ex) or ex.__class__.__name__}
					result['ok'] = False
					result['message'] = f'Saved here, but not copied to {target.label}: {result["cloud"]["message"]}'
		result['seconds'] = round((_now() - started).total_seconds(), 1)
		previous = status(config) or {}
		saved_status = {**result, 'scheduled_at': _fmt(started) if scheduled else previous.get('scheduled_at')}
		saved_status = {k: v for k, v in saved_status.items() if v is not None}
		config.save_server_settings({'backup_status': saved_status})
		return saved_status
	finally:
		_lock.release()


def tick(config) -> dict | None:
	"""Makes the scheduled backup if it's due; returns how it went, or None when none was due."""
	due = next_run(schedule(config), status(config))
	if due is None or due > _now():
		return None
	r = run(config, scheduled=True)
	if r['ok']:
		log.info('Backup saved: %s', r.get('file'))
	else:
		log.warning('Backup: %s', r.get('message'))
	return r


def _loop(config):
	while True:
		_wake.wait(CHECK_EVERY_SECONDS)
		_wake.clear()
		try:
			tick(config)
		except Exception:  # noqa: BLE001 - keep the thread going
			log.exception('Scheduled backup failed')


def start(config):
	"""Checks every minute whether a backup is due, in a thread of its own. The server calls this once it's serving."""
	global _thread
	if _thread is None:
		_thread = threading.Thread(target=_loop, args=(config,), name='backups', daemon=True)
		_thread.start()


def wake():
	_wake.set()
