"""SQLite access, using grocy's own schema.

The schema comes from grocy's migrations (copied into ./migrations), so an existing
grocy.db works as-is and a new one is created the same way grocy creates it.
"""

from __future__ import annotations

import math
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable

from .errors import GrocyError

MIGRATIONS_DIR = Path(__file__).parent / 'migrations'
IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')

_uniqid_lock = threading.Lock()
_uniqid_last = 0


def uniqid(prefix: str = '') -> str:
	"""PHP's uniqid(): 8 hex digits of seconds + 5 of microseconds, unique per process."""
	global _uniqid_last
	with _uniqid_lock:
		now = int(time.time() * 1_000_000)
		if now <= _uniqid_last:
			now = _uniqid_last + 1
		_uniqid_last = now
	sec, usec = divmod(now, 1_000_000)
	return f'{prefix}{sec:08x}{usec:05x}'


def quote_ident(name: str) -> str:
	if not IDENT.match(name):
		raise GrocyError(f'Invalid identifier {name}')
	return '"' + name + '"'


def _row_factory(cursor, row):
	# grocy's PDO connection uses NULL_EMPTY_STRING: empty strings come back as NULL
	return {col[0]: (None if value == '' else value) for col, value in zip(cursor.description, row)}


def _regexp(pattern, value):
	if pattern is None or value is None:
		return 0
	try:
		return 1 if re.search(pattern, str(value)) else 0
	except re.error:
		return 0


def _ceil(value):
	if value is None:
		return None
	return math.ceil(float(value))


# The tables Activity reads that don't say who added a row or how they were connected: Database.insert notes
# both for them in basil_activity_origin (migration 9035), when the request's Ctx has set Database.origin
ORIGIN_TABLES = frozenset({
	'stock_log', 'chores_log', 'chores', 'shopping_list', 'shopping_lists', 'meal_plan', 'recipes',
	'basil_recipe_requests', 'userobjects', 'basil_field_log', 'users', 'api_keys', 'basil_devices',
})


class Database:
	"""One connection, used by one request at a time."""

	def __init__(self, path: Path, user_setting=None):
		self.path = Path(path)
		self.conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None, check_same_thread=False)
		self.conn.row_factory = _row_factory
		self.conn.create_function('regexp', 2, _regexp, deterministic=True)
		self.conn.create_function('ceil', 1, _ceil, deterministic=True)
		self._user_setting = user_setting
		self.conn.create_function('grocy_user_setting', 1, self._grocy_user_setting)
		self._tx_depth = 0
		self._restore_mtime = None  # set by restore_changed_time inside a transaction, applied once it commits
		self.origin = None  # set by a request's Ctx: gives (user_id, via) for the rows it adds (ORIGIN_TABLES)

	def set_user_setting_resolver(self, resolver):
		self._user_setting = resolver

	def _grocy_user_setting(self, key):
		if self._user_setting is None:
			return None
		value = self._user_setting(key)
		if isinstance(value, bool):
			return int(value)
		if isinstance(value, (list, dict)):
			return None
		return value

	def close(self):
		self.conn.close()

	# ------------------------------------------------------------------ transactions

	@contextmanager
	def transaction(self):
		"""BEGIN IMMEDIATE ... COMMIT, rolled back on any exception. Nests (inner ones are no-ops)."""
		if self._tx_depth > 0:
			self._tx_depth += 1
			try:
				yield
			finally:
				self._tx_depth -= 1
			return

		self.conn.execute('BEGIN IMMEDIATE')
		self._tx_depth = 1
		try:
			yield
		except BaseException:
			self._tx_depth = 0
			self.conn.execute('ROLLBACK')
			self._apply_restore()
			raise
		self._tx_depth = 0
		self.conn.execute('COMMIT')
		self._apply_restore()

	# ------------------------------------------------------------------ queries

	def query(self, sql: str, params: Iterable | dict = ()) -> list[dict]:
		return self.conn.execute(sql, params).fetchall()

	def one(self, sql: str, params: Iterable | dict = ()) -> dict | None:
		return self.conn.execute(sql, params).fetchone()

	def scalar(self, sql: str, params: Iterable | dict = ()):
		row = self.conn.execute(sql, params).fetchone()
		return None if row is None else next(iter(row.values()))

	def execute(self, sql: str, params: Iterable | dict = ()) -> sqlite3.Cursor:
		return self.conn.execute(sql, params)

	def executescript(self, sql: str):
		self.conn.executescript(sql)

	@staticmethod
	def _value(v):
		if isinstance(v, bool):
			return int(v)
		return v

	def insert(self, table: str, data: dict) -> int:
		if not data:
			cur = self.conn.execute(f'INSERT INTO {quote_ident(table)} DEFAULT VALUES')
			self.note_origin(table, cur.lastrowid)
			return cur.lastrowid
		cols = ', '.join(quote_ident(k) for k in data)
		marks = ', '.join('?' for _ in data)
		cur = self.conn.execute(f'INSERT INTO {quote_ident(table)} ({cols}) VALUES ({marks})', [self._value(v) for v in data.values()])
		row_id = cur.lastrowid
		self.note_origin(table, row_id)
		return row_id

	def note_origin(self, table: str, row_id) -> None:
		"""Notes who added a row and how they were connected, for Activity, when the table is one it reads."""
		if self.origin is None or table not in ORIGIN_TABLES or row_id is None:
			return
		user_id, via = self.origin()
		try:
			self.conn.execute('INSERT OR REPLACE INTO basil_activity_origin (source, row_id, user_id, via) VALUES (?, ?, ?, ?)',
				[table, row_id, user_id, via])
		except sqlite3.OperationalError:  # before migration 9035
			pass

	def update(self, table: str, row_id, data: dict, key: str = 'id'):
		if not data:
			return
		sets = ', '.join(f'{quote_ident(k)} = ?' for k in data)
		self.conn.execute(f'UPDATE {quote_ident(table)} SET {sets} WHERE {quote_ident(key)} = ?', [self._value(v) for v in data.values()] + [row_id])

	def delete(self, table: str, row_id, key: str = 'id'):
		self.conn.execute(f'DELETE FROM {quote_ident(table)} WHERE {quote_ident(key)} = ?', [row_id])

	def get(self, table: str, row_id, key: str = 'id') -> dict | None:
		return self.one(f'SELECT * FROM {quote_ident(table)} WHERE {quote_ident(key)} = ?', [row_id])

	def columns(self, table: str) -> list[str]:
		return [r['name'] for r in self.query(f'PRAGMA table_info({quote_ident(table)})')]

	# ------------------------------------------------------------------ change time

	def changed_time(self) -> float:
		return os.path.getmtime(self.path)

	def restore_changed_time(self, mtime: float):
		"""Puts the file's modification time back to [mtime]. Inside a transaction the write only reaches the
		file at COMMIT, which would move it again, so it waits until then."""
		if self._tx_depth > 0:
			self._restore_mtime = mtime if self._restore_mtime is None else min(self._restore_mtime, mtime)
			return
		os.utime(self.path, (time.time(), mtime))

	def _apply_restore(self):
		mtime, self._restore_mtime = self._restore_mtime, None
		if mtime is not None:
			os.utime(self.path, (time.time(), mtime))


# ---------------------------------------------------------------------- migrations

def drop_name_unique(db: 'Database', table: str, migration: int):
	"""Rebuilds [table] from its own definition minus grocy's UNIQUE on name, keeping its rows, ids and next
	id, and its triggers and indexes as they were (read back, so a database from a newer grocy keeps its own).
	SQLite can't drop a constraint. Views and other tables' triggers name [table], and keep doing so: the
	rename runs with legacy_alter_table on, as grocy's own table rebuilds do. Migrations 9017 and 9037."""
	sql = db.scalar("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", [table])
	if not sql:
		return
	rebuilt = re.sub(r'(\bname\s+TEXT\s+NOT\s+NULL)\s+UNIQUE\b', r'\1', sql, count=1, flags=re.IGNORECASE)
	if rebuilt == sql:
		return  # Already without it
	old = f'{table}_{migration}_old'
	extras = [r['sql'] for r in db.query(
		"SELECT sql FROM sqlite_master WHERE tbl_name = ? AND type IN ('trigger', 'index') AND sql IS NOT NULL", [table])]
	columns = ', '.join(quote_ident(r['name']) for r in db.query(f'PRAGMA table_info({quote_ident(table)})'))
	seq = db.scalar('SELECT seq FROM sqlite_sequence WHERE name = ?', [table])
	db.execute('PRAGMA legacy_alter_table = ON')
	try:
		db.execute(f'ALTER TABLE {quote_ident(table)} RENAME TO {quote_ident(old)}')
		db.execute(rebuilt)
		db.execute(f'INSERT INTO {quote_ident(table)} ({columns}) SELECT {columns} FROM {quote_ident(old)}')
		db.execute(f'DROP TABLE {quote_ident(old)}')
		for statement in extras:
			db.execute(statement)
		if seq is not None:
			db.execute('UPDATE sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?', [seq, table])
			if db.scalar('SELECT COUNT(*) FROM sqlite_sequence WHERE name = ?', [table]) == 0:
				db.execute('INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)', [table, seq])
	finally:
		db.execute('PRAGMA legacy_alter_table = OFF')


def _php_migration(db: Database, number: int, config):
	"""Ports of grocy's migrations that are PHP rather than SQL."""
	if number == 27:
		# Default user "admin" with password "admin", as grocy creates it
		from .services.users import hash_password
		db.insert('users', {'username': 'admin', 'password': hash_password('admin')})
	elif number == 31:
		if db.scalar('SELECT COUNT(*) FROM quantity_units') == 0:
			db.insert('quantity_units', {'name': 'Piece', 'name_plural': 'Pieces'})
			db.insert('quantity_units', {'name': 'Pack', 'name_plural': 'Packs'})
		if db.scalar('SELECT COUNT(*) FROM locations') == 0:
			db.insert('locations', {'name': 'Fridge'})
	elif number == 63:
		db.execute("UPDATE shopping_lists SET name = 'Shopping list' WHERE id = 1")
	elif number == 144:
		from .services.stock import compact_stock_entries
		compact_stock_entries(db)
	elif number == 162:
		pass  # Only acts on an old config.php setting
	elif number == 240:
		pass  # Removes an old grocy plugin file
	elif number == 242:
		rows = db.query('''SELECT s1.id FROM stock s1 WHERE IFNULL(s1.open, 0) = 1
			AND EXISTS (SELECT 1 FROM stock s2 WHERE s2.stock_id = s1.stock_id AND IFNULL(s2.open, 0) = 0)''')
		for row in rows:
			db.execute('UPDATE stock SET stock_id = ? WHERE id = ?', [uniqid(), row['id']])
	elif number == 8888:
		if not config['FEATURE_FLAG_STOCK_LOCATION_TRACKING'] and db.scalar('SELECT COUNT(*) FROM locations WHERE id = 1') == 0:
			db.insert('locations', {'id': 1, 'name': 'Default'})
	elif number == 9006:
		# Basil's own, in Python because each user's module levels come from their grocy permissions
		from .services import module_access
		module_access.migrate_9006(db)
	elif number == 9014:
		# Basil's own: grocy's equipment and batteries become custom entities and chores, and their
		# manuals move to the custom field files (services/equipment_batteries.py)
		from .services import equipment_batteries
		return equipment_batteries.migrate_9014(db, getattr(config, 'storage_path', None))
	elif number == 9016:
		# Basil's own: items already in a numbered list get their codes (services/item_codes.py)
		from .services import item_codes
		item_codes.migrate_9016(db)
	elif number == 9017:
		# Basil's own: chores may share a name (services/chores.py)
		from .services import chores
		chores.migrate_9017(db)
	elif number == 9019:
		# Basil's own: grocy's tasks go, rows and all; Chores do their job (services/grocy_tasks.py)
		from .services import grocy_tasks
		grocy_tasks.migrate_9019(db)
	elif number == 9030:
		# Basil's own: a chore can be paused for a stretch of days (services/chores.py)
		from .services import chores
		chores.migrate_9030(db)
	elif number == 9037:
		# Basil's own: products may share a name, such as two brands' "Black Cherry Yogurt"; their barcodes
		# tell them apart. Grocy's import brings unique names, so it has nothing to fill.
		drop_name_unique(db, 'products', 9037)
	elif number == 9039:
		# Basil's own: a meal plan entry's Instructions, AI Generated and Picture become columns, copied from the
		# custom fields the apps kept them in (services/meal_fields.py)
		from .services import meal_fields
		meal_fields.migrate_9039(db)


# grocy's PHP migrations, ported, and Basil's own that need Python (9006, 9014, 9016, 9017, 9019, 9030, 9037, 9039)
PHP_MIGRATIONS = {27, 31, 63, 144, 162, 240, 242, 8888, 9006, 9014, 9016, 9017, 9019, 9030, 9037, 9039}
DOALWAYS_MIGRATION_ID = 8888


def migrate(config) -> int:
	"""Brings the database up to date. Returns the number of migrations applied."""
	config.data_dir.mkdir(parents=True, exist_ok=True)
	db = Database(config.db_path)
	try:
		db.execute("CREATE TABLE IF NOT EXISTS migrations (migration INTEGER NOT NULL PRIMARY KEY UNIQUE, execution_time_timestamp DATETIME DEFAULT (datetime('now', 'localtime')))")
		done = {r['migration'] for r in db.query('SELECT migration FROM migrations')}

		steps: list[tuple[str, int, Path | None]] = []
		for f in MIGRATIONS_DIR.glob('*.sql'):
			steps.append((f.name, int(f.stem), f))
		for n in PHP_MIGRATIONS:
			steps.append((f'{n:04d}.php', n, None))
		steps.sort(key=lambda s: s[0])

		applied = 0
		for _, number, path in steps:
			always = number == DOALWAYS_MIGRATION_ID
			if number in done and not always:
				continue
			if path is not None:
				sql = path.read_text(encoding='utf-8')
				record = '' if always else f'INSERT INTO migrations (migration) VALUES ({number});'
				try:
					db.executescript(f'BEGIN;\n{sql}\n;{record}\nCOMMIT;')
				except Exception:
					if db.conn.in_transaction:
						db.execute('ROLLBACK')
					raise
			else:
				with db.transaction():
					after = _php_migration(db, number, config)
					if not always:
						db.execute('INSERT INTO migrations (migration) VALUES (?)', [number])
				if after:
					after()  # Once it's committed: e.g. removing files it copied
			if not always:
				done.add(number)
				applied += 1

		if applied:
			db.execute('VACUUM')
		return applied
	finally:
		db.close()
