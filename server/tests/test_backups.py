"""Backups: export, restore, the schedule and the cloud targets (services/backups.py, backup_targets.py)."""

import datetime as dt
import io
import json
import sqlite3
import threading
import zipfile
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from conftest import Api

from basil_server.services import backup_targets, backups


def _products(api):
	return sorted(p['name'] for p in api.get('/objects/products'))


def _add_product(api, name):
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': qu, 'qu_id_price': qu})['created_object_id']


def _export(api) -> bytes:
	res = api._call('GET', '/admin/backups/export', expect=200)
	assert res.headers['content-type'] == 'application/zip'
	assert 'attachment; filename="basil-backup-' in res.headers['content-disposition']
	return res.content


def _restore(api, content: bytes, expect=200, **kw):
	res = api._call('POST', '/admin/backups/restore', content=content, expect=expect,
		headers={'Content-Type': 'application/octet-stream', **kw.pop('headers', {})})
	return res.json()


def _picture(config, name='oat-milk.jpg', data=b'\xff\xd8 a picture'):
	folder = config.storage_path / 'productpictures'
	folder.mkdir(parents=True, exist_ok=True)
	(folder / name).write_bytes(data)
	return folder / name


@pytest.fixture
def kid_api(api, client):
	api.post('/users', {'username': 'kid', 'password': 'kidkidkid'}, expect=204)
	uid = [u for u in api.get('/users') if u['username'] == 'kid'][0]['id']
	return Api(client, api.post('/admin/api-keys', {'user_id': uid, 'description': 'kid'})['api_key'])


# ------------------------------------------------------------------ export

def test_export_is_a_zip_of_the_database_and_files(api, config):
	_add_product(api, 'Oat Milk')
	_picture(config)
	_picture(config, 'oat-milk__downscaledto40xauto.jpg')  # made again when asked: left out
	z = zipfile.ZipFile(io.BytesIO(_export(api)))
	names = set(z.namelist())
	assert names == {'basil-backup.json', 'grocy.db', 'storage/productpictures/oat-milk.jpg'}
	manifest = json.loads(z.read('basil-backup.json'))
	assert manifest['format'] == 1 and manifest['latest_migration'] >= 9025
	assert z.read('storage/productpictures/oat-milk.jpg') == b'\xff\xd8 a picture'
	# A working database, with what was in it
	db_file = config.data_dir / 'check.db'
	db_file.write_bytes(z.read('grocy.db'))
	conn = sqlite3.connect(db_file)
	assert conn.execute("SELECT name FROM products").fetchall() == [('Oat Milk',)]
	conn.close()
	# The settings file with the server's secrets isn't in it
	config.save_server_settings({'gemini_api_key': 'example-key'})
	assert 'basil-settings.json' not in zipfile.ZipFile(io.BytesIO(_export(api))).namelist()
	# No temporary files left behind
	assert not [p for p in (config.data_dir / 'backups').iterdir() if p.name.startswith('.')]


def test_backups_are_for_admins_only(kid_api):
	for method, path in (('GET', '/admin/backups'), ('GET', '/admin/backups/export'), ('POST', '/admin/backups/run'),
			('POST', '/admin/backups/restore'), ('PUT', '/admin/backups'), ('POST', '/admin/backups/test')):
		res = kid_api._call(method, path, json={} if method == 'PUT' else None,
			content=b'x' if path.endswith('restore') else None)
		assert res.status_code == 403, (method, path, res.text)


# ------------------------------------------------------------------ restore

def test_restore_puts_a_backup_back_and_keeps_what_was_there(api, config):
	_add_product(api, 'Oat Milk')
	_picture(config)
	backup = _export(api)

	_add_product(api, 'Rye Bread')
	_picture(config, 'rye.jpg')
	(config.storage_path / 'productpictures' / 'oat-milk.jpg').unlink()
	assert _products(api) == ['Oat Milk', 'Rye Bread']

	r = _restore(api, backup)
	assert r['restored'] and r['files_restored'] and r['migrations_applied'] == 0
	assert r['counts']['products'] == 1
	# The next request reads the restored database: no restart
	assert _products(api) == ['Oat Milk']
	pictures = config.storage_path / 'productpictures'
	assert sorted(p.name for p in pictures.iterdir()) == ['oat-milk.jpg']

	# What was there is saved, and shows in the list
	safety = config.data_dir / 'backups' / r['before_restore']
	assert (safety / 'storage' / 'productpictures' / 'rye.jpg').exists()
	saved = api.get('/admin/backups')['saved']
	assert saved[0]['name'] == r['before_restore'] and saved[0]['kind'] == 'folder'
	assert r['before_restore'] in {b['name'] for b in api.get('/admin/database')['backups']}

	# ...and can be restored in turn, which undoes the restore
	r2 = api.post(f"/admin/backups/saved/{r['before_restore']}/restore")
	assert _products(api) == ['Oat Milk', 'Rye Bread']
	assert sorted(p.name for p in pictures.iterdir()) == ['rye.jpg']
	assert r2['before_restore'] != r['before_restore']
	# No staging folders left behind
	assert not [p for p in config.data_dir.iterdir() if p.name.startswith('.restore')]


def test_a_bare_database_restores_and_keeps_the_files(api, config):
	_add_product(api, 'Oat Milk')
	_picture(config)
	db_bytes = zipfile.ZipFile(io.BytesIO(_export(api))).read('grocy.db')
	_add_product(api, 'Rye Bread')
	r = _restore(api, db_bytes)
	assert not r['files_restored'] and any('kept' in n for n in r['notes'])
	assert _products(api) == ['Oat Milk']
	assert (config.storage_path / 'productpictures' / 'oat-milk.jpg').exists()


def test_an_older_backup_is_migrated(api, config):
	backup = _export(api)
	# As if made before migration 9025 (which only redefines a view, so it can run again)
	z = zipfile.ZipFile(io.BytesIO(backup))
	db_file = config.data_dir / 'old.db'
	db_file.write_bytes(z.read('grocy.db'))
	conn = sqlite3.connect(db_file)
	conn.execute('DELETE FROM migrations WHERE migration = 9025')
	conn.commit()
	conn.close()
	r = _restore(api, db_file.read_bytes())
	assert r['migrations_applied'] == 1
	assert 9025 in {m for (m,) in sqlite3.connect(config.db_path).execute('SELECT migration FROM migrations')}


def test_a_zipped_folder_restores(api, config):
	_add_product(api, 'Oat Milk')
	_picture(config)
	z = zipfile.ZipFile(io.BytesIO(_export(api)))
	buf = io.BytesIO()
	with zipfile.ZipFile(buf, 'w') as out:
		for name in z.namelist():
			out.writestr('before-restore-20260101-000000/' + name, z.read(name))
	_add_product(api, 'Rye Bread')
	assert _restore(api, buf.getvalue())['files_restored']
	assert _products(api) == ['Oat Milk']


def _zip(files: dict) -> bytes:
	buf = io.BytesIO()
	with zipfile.ZipFile(buf, 'w') as z:
		for name, data in files.items():
			z.writestr(name, data)
	return buf.getvalue()


def test_what_isnt_a_backup_is_refused_and_nothing_changes(api, config, tmp_path):
	_add_product(api, 'Oat Milk')
	before = (config.data_dir / 'grocy.db').read_bytes()

	assert "isn't a backup" in _restore(api, b'hello', expect=400)['error_message']
	assert 'as the body' in _restore(api, b'', expect=400)['error_message']
	assert 'no grocy.db' in _restore(api, _zip({'notes.txt': 'hi'}), expect=400)['error_message']
	assert "isn't an SQLite database" in _restore(api, _zip({'grocy.db': 'not a database'}), expect=400)['error_message']

	other = tmp_path / 'other.db'
	conn = sqlite3.connect(other)
	conn.execute('CREATE TABLE notes (id INTEGER)')
	conn.commit()
	conn.close()
	assert "isn't a Basil or grocy database" in _restore(api, other.read_bytes(), expect=400)['error_message']

	# From a newer server: a migration this one doesn't know
	newer = tmp_path / 'newer.db'
	newer.write_bytes(zipfile.ZipFile(io.BytesIO(_export(api))).read('grocy.db'))
	conn = sqlite3.connect(newer)
	conn.execute('INSERT INTO migrations (migration) VALUES (9999)')
	conn.commit()
	conn.close()
	assert 'newer Basil Server' in _restore(api, newer.read_bytes(), expect=400)['error_message']

	assert _products(api) == ['Oat Milk']
	assert (config.data_dir / 'grocy.db').read_bytes() == before
	assert not (config.data_dir / 'backups').exists() or not [p for p in (config.data_dir / 'backups').iterdir()
		if p.name.startswith('before-restore')]
	assert not [p for p in config.data_dir.iterdir() if p.name.startswith('.restore')]


def test_a_zip_cant_write_outside_the_storage_folder(api, config):
	db_bytes = zipfile.ZipFile(io.BytesIO(_export(api))).read('grocy.db')
	r = _restore(api, _zip({'grocy.db': db_bytes, 'storage/productpictures/ok.jpg': b'ok',
		'storage/../../escaped.txt': b'no', '../escaped.txt': b'no', '/tmp/escaped.txt': b'no',
		'basil-settings.json': '{"gemini_api_key": "example"}'}))
	assert r['files_restored']
	assert (config.storage_path / 'productpictures' / 'ok.jpg').read_bytes() == b'ok'
	assert not list(config.data_dir.parent.rglob('escaped.txt'))
	assert 'gemini_api_key' not in config.server_settings()


def test_the_admin_who_restores_stays_signed_in(api, client, config):
	backup = _export(api)  # from before the session existed
	token = client.post('/api/admin/login', json={'username': 'admin', 'password': 'admin'}).json()['token']
	session = {'BASIL-SESSION': token}
	res = client.post('/api/admin/backups/restore', content=backup, headers={**session, 'Content-Type': 'application/octet-stream'})
	assert res.status_code == 200, res.text
	assert client.get('/api/admin/me', headers=session).status_code == 200


def test_one_backup_or_restore_at_a_time(api, config):
	backup = _export(api)
	backups._lock.acquire()
	try:
		assert 'already running' in _restore(api, backup, expect=409)['error_message']
	finally:
		backups._lock.release()


# ------------------------------------------------------------------ saved backups

def test_saved_backups_download_and_delete(api, config):
	_picture(config)
	run = api.post('/admin/backups/run')
	assert run['ok'] and run['file'].startswith('basil-backup-') and run['files'] == 1 and not run['scheduled']
	_restore(api, _export(api))  # makes a before-restore folder
	saved = {b['name']: b for b in api.get('/admin/backups')['saved']}
	folder = next(n for n in saved if n.startswith('before-restore-'))
	assert saved[run['file']]['kind'] == 'zip' and saved[run['file']]['scheduled']
	assert saved[folder]['kind'] == 'folder' and not saved[folder]['scheduled']

	res = api._call('GET', f"/admin/backups/saved/{run['file']}", expect=200)
	assert 'grocy.db' in zipfile.ZipFile(io.BytesIO(res.content)).namelist()
	res = api._call('GET', f'/admin/backups/saved/{folder}', expect=200)
	assert {'grocy.db', 'basil-backup.json'} <= set(zipfile.ZipFile(io.BytesIO(res.content)).namelist())
	assert f'filename="{folder}.zip"' in res.headers['content-disposition']

	for bad in ('..%2Fgrocy.db', '.hidden', 'nothing.zip', 'grocy.db'):
		api._call('GET', f'/admin/backups/saved/{bad}', expect=404)
	api.delete(f'/admin/backups/saved/{folder}')
	api.delete(f"/admin/backups/saved/{run['file']}")
	assert api.get('/admin/backups')['saved'] == []
	assert config.db_path.exists()


# ------------------------------------------------------------------ the schedule

def test_schedule_settings(api, config):
	assert api.get('/admin/backups')['settings'] == {'schedule': 'off', 'at': '03:00', 'keep': 7}
	assert api.get('/admin/backups')['next_run'] is None
	api.put('/admin/backups', {'schedule': 'daily', 'at': '4:30', 'keep': 3})
	got = api.get('/admin/backups')
	assert got['settings'] == {'schedule': 'daily', 'at': '04:30', 'keep': 3}
	assert got['next_run'].endswith('04:30:00')
	for body, message in (({'schedule': 'hourly'}, 'off, daily or weekly'), ({'at': '25:00'}, 'a time like'),
			({'keep': 0}, 'between 1 and 365'), ({'keep': 'many'}, 'a number')):
		assert message in api.put('/admin/backups', body, expect=400)['error_message']


def _clock(monkeypatch) -> list:
	"""A clock the test sets: clock[0] is now."""
	clock = [dt.datetime(2026, 12, 1, 3, 0, 5)]
	monkeypatch.setattr(backups, '_now', lambda: clock[0])
	return clock


def _sched(schedule='daily', at='03:00', since='2026-12-01 10:00:00'):
	return {'schedule': schedule, 'at': at, 'keep': 7, 'since': since}


def test_next_run():
	t = dt.datetime
	assert backups.next_run(_sched('off'), None) is None
	# First: the time of day's next turn after the schedule was set
	assert backups.next_run(_sched(), None) == t(2026, 12, 2, 3, 0)
	assert backups.next_run(_sched(at='22:15'), None) == t(2026, 12, 1, 22, 15)
	# Then a day, or a week, after the last scheduled one
	last = {'scheduled_at': '2026-12-05 03:00:41'}
	assert backups.next_run(_sched(), last) == t(2026, 12, 6, 3, 0)
	assert backups.next_run(_sched('weekly'), last) == t(2026, 12, 12, 3, 0)
	# A Back up now doesn't move the schedule
	assert backups.next_run(_sched(), {'at': '2026-12-05 15:00:00', 'scheduled_at': '2026-12-05 03:00:41'}) == t(2026, 12, 6, 3, 0)
	# A schedule set again counts from then, not from runs before it
	assert backups.next_run(_sched(since='2026-12-10 09:00:00'), last) == t(2026, 12, 11, 3, 0)


def test_scheduled_runs_keep_the_last_n(api, config, monkeypatch):
	api.put('/admin/backups', {'schedule': 'daily', 'keep': 2})
	clock = _clock(monkeypatch)
	names = []
	for day in (1, 2, 3):
		clock[0] = dt.datetime(2026, 12, day, 3, 0, 5)
		names.append(backups.run(config, scheduled=True)['file'])
	left = sorted(p.name for p in (config.data_dir / 'backups').glob('basil-backup-*.zip'))
	assert left == sorted(names[1:])
	status = api.get('/admin/backups')['status']
	assert status['ok'] and status['scheduled'] and status['file'] == names[-1]
	assert status['scheduled_at'] == status['at']


def test_a_backup_is_made_when_its_due(config, api):
	api.put('/admin/backups', {'schedule': 'daily', 'at': '03:00'})
	assert backups.tick(config) is None  # set just now: the first one is at 03:00 to come
	config.save_server_settings({'backup': {**backups.schedule(config), 'since': '2026-01-01 00:00:00'}})
	r = backups.tick(config)  # long overdue, as after the server was off
	assert r['ok'] and r['scheduled']
	assert backups.tick(config) is None  # the next one is tomorrow
	api.put('/admin/backups', {'schedule': 'off'})
	config.save_server_settings({'backup_status': {**backups.status(config), 'scheduled_at': '2026-01-01 03:00:00'}})
	assert backups.tick(config) is None


# ------------------------------------------------------------------ WebDAV

class FakeDav:
	"""A WebDAV folder in memory."""

	def __init__(self, user='demo', password='demo-pass'):
		self.files: dict[str, bytes] = {}
		self.folder = False
		self.auth = httpx.BasicAuth(user, password)._auth_header

	def __call__(self, request: httpx.Request) -> httpx.Response:
		if request.headers.get('authorization') != self.auth:
			return httpx.Response(401)
		path = unquote(request.url.path)
		assert path.startswith('/dav/Basil backups/')
		name = path[len('/dav/Basil backups/'):]
		if request.method == 'MKCOL':
			self.folder = True
			return httpx.Response(201)
		if not self.folder:
			return httpx.Response(404 if request.method != 'PUT' else 409)
		if request.method == 'PROPFIND':
			hrefs = [request.url.path] + ([request.url.path + n.replace(' ', '%20') for n in self.files]
				if request.headers.get('depth') == '1' else [])
			body = '<d:multistatus xmlns:d="DAV:">' + ''.join(f'<d:response><d:href>{h}</d:href></d:response>' for h in hrefs) + '</d:multistatus>'
			return httpx.Response(207, content=body.encode())
		if request.method == 'PUT':
			self.files[name] = request.read()
			return httpx.Response(201)
		if request.method == 'DELETE':
			return httpx.Response(204 if self.files.pop(name, None) is not None else 404)
		return httpx.Response(405)


@pytest.fixture
def dav(monkeypatch):
	fake = FakeDav()
	monkeypatch.setattr(backup_targets, 'TRANSPORT', httpx.MockTransport(fake))
	return fake


def test_webdav_gets_a_copy_and_keeps_the_last_n(api, config, dav, monkeypatch):
	api.put('/admin/backups', {'schedule': 'daily', 'keep': 2, 'cloud': {'type': 'webdav',
		'url': 'https://cloud.example.org/dav/Basil backups', 'username': 'demo', 'password': 'demo-pass'}})
	got = api.get('/admin/backups')['cloud']
	assert got == {'type': 'webdav', 'url': 'https://cloud.example.org/dav/Basil%20backups/', 'username': 'demo',
		'password_set': True}
	assert 'demo-pass' not in json.dumps(api.get('/admin/backups'))

	assert 'backups go in /dav/Basil backups/' in api.post('/admin/backups/test')['message']
	assert dav.folder

	clock = _clock(monkeypatch)
	for day in (1, 2, 3):
		clock[0] = dt.datetime(2026, 12, day, 3, 0, 5)
		r = api.post('/admin/backups/run')
		assert r['ok'] and r['cloud']['ok'] and r['cloud']['target'] == 'WebDAV (cloud.example.org)'
	assert sorted(dav.files) == ['basil-backup-20261202-030005.zip', 'basil-backup-20261203-030005.zip']
	assert 'grocy.db' in zipfile.ZipFile(io.BytesIO(dav.files['basil-backup-20261203-030005.zip'])).namelist()

	# Saving without the password keeps it
	api.put('/admin/backups', {'cloud': {'type': 'webdav', 'url': 'https://cloud.example.org/dav/Basil%20backups/',
		'username': 'demo'}})
	assert config.server_settings()['backup_cloud']['password'] == 'demo-pass'


def test_a_cloud_failure_is_reported_and_the_local_copy_kept(api, config, dav):
	api.put('/admin/backups', {'cloud': {'type': 'webdav', 'url': 'https://cloud.example.org/dav/Basil backups/',
		'username': 'demo', 'password': 'wrong'}})
	assert 'username or password' in api.post('/admin/backups/test', expect=502)['error_message']
	r = api.post('/admin/backups/run')
	assert not r['ok'] and not r['cloud']['ok']
	assert r['message'].startswith('Saved here, but not copied to WebDAV')
	assert (config.data_dir / 'backups' / r['file']).exists()
	assert api.get('/admin/backups')['status']['message'] == r['message']


def test_cloud_settings_are_checked(api):
	for cloud, message in (({'type': 'dropbox'}, 'none, gdrive or webdav'),
			({'type': 'webdav', 'url': 'ftp://example.org/x'}, 'WebDAV address'),
			({'type': 'gdrive', 'client_id': 'abc', 'client_secret': 'x'}, 'apps.googleusercontent.com'),
			({'type': 'gdrive', 'client_id': '1-a.apps.googleusercontent.com'}, 'client secret')):
		assert message in api.put('/admin/backups', {'cloud': cloud}, expect=400)['error_message']
	assert 'No cloud target' in api.post('/admin/backups/test', expect=400)['error_message']


# ------------------------------------------------------------------ Google Drive

CLIENT_ID = '123-example.apps.googleusercontent.com'


class FakeGoogle:
	"""Google's device sign-in and the parts of Drive the server uses."""

	def __init__(self):
		self.pending = 1  # polls answered "pending" before the admin says yes
		self.files: dict[str, dict] = {}
		self.uploads: dict[str, dict] = {}
		self.next_id = 0
		self.refreshes = 0

	def _id(self):
		self.next_id += 1
		return f'id{self.next_id}'

	def __call__(self, request: httpx.Request) -> httpx.Response:
		url = str(request.url)
		form = parse_qs(request.content.decode()) if request.headers.get('content-type', '').startswith('application/x-www-form') else {}
		if url == backup_targets.GOOGLE_DEVICE_CODE:
			assert form['scope'] == [backup_targets.DRIVE_SCOPE] and form['client_id'] == [CLIENT_ID]
			return httpx.Response(200, json={'device_code': 'dev-1', 'user_code': 'ABCD-EFGH',
				'verification_url': 'https://www.google.com/device', 'expires_in': 1800, 'interval': 5})
		if url == backup_targets.GOOGLE_TOKEN:
			assert form['client_secret'] == ['example-secret']
			if form['grant_type'] == ['refresh_token']:
				assert form['refresh_token'] == ['refresh-1']
				self.refreshes += 1
				return httpx.Response(200, json={'access_token': 'access-2', 'expires_in': 3599})
			if self.pending:
				self.pending -= 1
				return httpx.Response(428, json={'error': 'authorization_pending'})
			return httpx.Response(200, json={'access_token': 'access-1', 'refresh_token': 'refresh-1', 'expires_in': 3599})
		assert request.headers['authorization'] in ('Bearer access-1', 'Bearer access-2')
		parts = urlsplit(url)
		if url.startswith(backup_targets.DRIVE_ABOUT.split('?')[0]):
			return httpx.Response(200, json={'user': {'emailAddress': 'alex@example.com'}})
		if url.startswith(backup_targets.DRIVE_UPLOAD):
			meta = json.loads(request.content)
			upload = self._id()
			self.uploads[upload] = meta
			assert request.headers['x-upload-content-type'] == 'application/zip'
			return httpx.Response(200, headers={'location': f'https://www.googleapis.com/upload/session/{upload}'})
		if parts.path.startswith('/upload/session/'):
			meta = self.uploads.pop(parts.path.rsplit('/', 1)[-1])
			file_id = self._id()
			self.files[file_id] = {**meta, 'id': file_id, 'data': request.read(), 'trashed': False}
			return httpx.Response(200, json={'id': file_id})
		if parts.path == '/drive/v3/files' and request.method == 'POST':
			meta = json.loads(request.content)
			assert meta['mimeType'] == backup_targets.FOLDER_MIME
			file_id = self._id()
			self.files[file_id] = {**meta, 'id': file_id, 'trashed': False}
			return httpx.Response(200, json={'id': file_id})
		if parts.path == '/drive/v3/files' and request.method == 'GET':
			q = parse_qs(parts.query)['q'][0]
			if q.startswith('name = '):  # a folder at the top, by name
				name = q.split("'")[1]
				return httpx.Response(200, json={'files': [{'id': f['id']} for f in self.files.values() if f['name'] == name
					and f.get('mimeType') == backup_targets.FOLDER_MIME and not f.get('parents') and not f['trashed']]})
			folder = q.split("'")[1]
			listed = [{'id': f['id'], 'name': f['name']} for f in self.files.values()
				if folder in f.get('parents', []) and not f['trashed']]
			return httpx.Response(200, json={'files': listed})
		if parts.path.startswith('/drive/v3/files/'):
			f = self.files.get(parts.path.rsplit('/', 1)[-1])
			if f is None:
				return httpx.Response(404, json={'error': {'message': 'File not found'}})
			if request.method == 'PATCH':
				f.update(json.loads(request.content))
				query = parse_qs(parts.query)
				if 'addParents' in query:
					gone = query.get('removeParents', [''])[0].split(',')
					f['parents'] = [p for p in f.get('parents', []) if p not in gone] + query['addParents']
			return httpx.Response(200, json={'id': f['id'], 'name': f['name'], 'parents': f.get('parents', []), 'trashed': f['trashed']})
		return httpx.Response(400, json={'error': {'message': 'unexpected ' + url}})


@pytest.fixture
def google(monkeypatch):
	fake = FakeGoogle()
	monkeypatch.setattr(backup_targets, 'TRANSPORT', httpx.MockTransport(fake))
	backup_targets._tokens.clear()
	backup_targets._device.clear()
	return fake


def test_the_folder_from_before_moves_into_basil_backup(api, config, google, monkeypatch):
	"""Before 0.8.15 backups went in "Basil backups" at the top of the Drive: it moves, backups and all."""
	api.put('/admin/backups', {'keep': 2, 'cloud': {'type': 'gdrive', 'client_id': CLIENT_ID, 'client_secret': 'example-secret'}})
	api.post('/admin/backups/gdrive/connect')
	google.pending = 0
	assert api.post('/admin/backups/gdrive/poll')['state'] == 'connected'
	google.files['old'] = {'id': 'old', 'name': 'Basil backups', 'mimeType': backup_targets.FOLDER_MIME, 'trashed': False}
	for day in (1, 2):
		google.files[f'b{day}'] = {'id': f'b{day}', 'name': f'basil-backup-2026120{day}-030005.zip', 'parents': ['old'], 'trashed': False}
	cloud = backup_targets.raw(config)
	config.save_server_settings({'backup_cloud': {**cloud, 'folder_id': 'old'}})

	clock = _clock(monkeypatch)
	clock[0] = dt.datetime(2026, 12, 3, 3, 0, 5)
	r = api.post('/admin/backups/run')
	assert r['ok'] and r['cloud']['removed'] == 1 and google.files['b1']['trashed'] and not google.files['b2']['trashed']
	basil = next(f for f in google.files.values() if f['name'] == 'Basil')
	assert google.files['old']['name'] == 'Backup' and google.files['old']['parents'] == [basil['id']]
	assert not [f for f in google.files.values() if f['name'] == 'Backup' and f['id'] != 'old']
	# Once moved, it stays put
	clock[0] = dt.datetime(2026, 12, 4, 3, 0, 5)
	assert api.post('/admin/backups/run')['ok']
	assert len([f for f in google.files.values() if f['name'] == 'Basil']) == 1


def test_google_drive_connects_and_gets_the_backups(api, config, google, monkeypatch):
	assert 'Save a Google Drive client' in api.post('/admin/backups/gdrive/connect', expect=400)['error_message']
	api.put('/admin/backups', {'keep': 2, 'cloud': {'type': 'gdrive', 'client_id': CLIENT_ID, 'client_secret': 'example-secret'}})
	cloud = api.get('/admin/backups')['cloud']
	assert cloud == {'type': 'gdrive', 'client_id': CLIENT_ID, 'client_secret_set': True, 'connected': False,
		'account': None, 'folder': 'Basil/Backup'}
	assert 'Connect Google Drive first' in api.post('/admin/backups/test', expect=400)['error_message']

	code = api.post('/admin/backups/gdrive/connect')
	assert code['user_code'] == 'ABCD-EFGH' and code['verification_url'] == 'https://www.google.com/device'
	assert api.post('/admin/backups/gdrive/poll') == {'state': 'pending', 'interval': 5}
	assert api.post('/admin/backups/gdrive/poll') == {'state': 'connected', 'account': 'alex@example.com'}
	assert api.post('/admin/backups/gdrive/poll') == {'state': 'expired'}  # nothing waiting any more
	cloud = api.get('/admin/backups')['cloud']
	assert cloud['connected'] and cloud['account'] == 'alex@example.com'
	text = json.dumps(api.get('/admin/backups'))
	assert 'example-secret' not in text and 'refresh-1' not in text

	assert 'as alex@example.com; backups go in its "Basil/Backup" folder' in api.post('/admin/backups/test')['message']
	basil = [f for f in google.files.values() if f.get('mimeType') == backup_targets.FOLDER_MIME and f['name'] == 'Basil']
	assert len(basil) == 1 and not basil[0].get('parents')  # at the top of the Drive
	folders = [f for f in google.files.values() if f.get('mimeType') == backup_targets.FOLDER_MIME and f['name'] == 'Backup']
	assert len(folders) == 1 and folders[0]['parents'] == [basil[0]['id']]

	clock = _clock(monkeypatch)
	for day in (1, 2, 3):
		clock[0] = dt.datetime(2026, 12, day, 3, 0, 5)
		r = api.post('/admin/backups/run')
		assert r['ok'] and r['cloud'] == {'ok': True, 'target': 'Google Drive', 'removed': r['cloud']['removed']}
	in_drive = {f['name']: f for f in google.files.values() if f.get('parents') == [folders[0]['id']]}
	assert sorted(n for n, f in in_drive.items() if not f['trashed']) == ['basil-backup-20261202-030005.zip',
		'basil-backup-20261203-030005.zip']
	assert in_drive['basil-backup-20261201-030005.zip']['trashed']  # to the trash, not deleted
	assert 'grocy.db' in zipfile.ZipFile(io.BytesIO(in_drive['basil-backup-20261203-030005.zip']['data'])).namelist()

	# A folder that went to the trash is made again, in the same Basil folder
	clock[0] = dt.datetime(2026, 12, 4, 3, 0, 5)
	folders[0]['trashed'] = True
	assert api.post('/admin/backups/run')['ok']
	again = [f for f in google.files.values() if f['name'] == 'Backup' and not f['trashed']]
	assert len(again) == 1 and again[0]['parents'] == [basil[0]['id']]
	assert len([f for f in google.files.values() if f['name'] == 'Basil']) == 1

	# The access token runs out: the refresh token gets another
	backup_targets._tokens.clear()
	clock[0] = dt.datetime(2026, 12, 5, 3, 0, 5)
	assert api.post('/admin/backups/run')['ok'] and google.refreshes == 1

	# Saving again without the secret keeps the connection
	api.put('/admin/backups', {'cloud': {'type': 'gdrive', 'client_id': CLIENT_ID}})
	assert api.get('/admin/backups')['cloud']['connected']
	# Clearing the target forgets it all
	api.put('/admin/backups', {'cloud': {'type': 'none'}})
	assert api.get('/admin/backups')['cloud'] is None
	assert 'backup_cloud' not in config.server_settings()


def test_google_says_no(api, google):
	api.put('/admin/backups', {'cloud': {'type': 'gdrive', 'client_id': CLIENT_ID, 'client_secret': 'example-secret'}})
	api.post('/admin/backups/gdrive/connect')
	google.pending = 0

	def deny(request):
		if str(request.url) == backup_targets.GOOGLE_TOKEN:
			return httpx.Response(403, json={'error': 'access_denied'})
		return google(request)
	backup_targets.TRANSPORT = httpx.MockTransport(deny)
	assert api.post('/admin/backups/gdrive/poll') == {'state': 'denied'}
	assert not api.get('/admin/backups')['cloud']['connected']
