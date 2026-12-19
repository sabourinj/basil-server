"""The database viewer behind /database: browse tables and views, and run read-only SQL.

Everything goes through its own connection, opened read-only (mode=ro, PRAGMA query_only) with an
SQLite authorizer on it. The authorizer turns the secret columns into NULL wherever a statement reads
them, through views and joins as well, and refuses anything that isn't reading: ATTACH, writes, and
PRAGMAs other than the informational ones.
"""

from __future__ import annotations

import re
import sqlite3
import time

from ..db import _ceil, _regexp, quote_ident
from ..errors import GrocyError
from ..query import build_where

# (table, column) pairs nobody sees here: password hashes, API keys and session token hashes
SECRET_COLUMNS = {('users', 'password'), ('api_keys', 'api_key'), ('sessions', 'token_hash')}

# PRAGMAs that only describe the database: these take a table or index name...
PRAGMAS_WITH_ARG = {
	'table_info', 'table_xinfo', 'table_list', 'index_list', 'index_info', 'index_xinfo', 'foreign_key_list',
	'foreign_key_check', 'integrity_check', 'quick_check',
}
# ...and these only report: `PRAGMA journal_mode` is allowed, `PRAGMA journal_mode = DELETE` isn't
READ_PRAGMAS = PRAGMAS_WITH_ARG | {
	'foreign_keys', 'user_version', 'schema_version', 'application_id', 'page_count', 'page_size',
	'freelist_count', 'journal_mode', 'encoding', 'compile_options', 'collation_list', 'function_list',
	'pragma_list', 'database_list',
}

SQL_MAX_ROWS = 1000
SQL_SECONDS = 5
PAGE_MAX = 500
BLOB_PREVIEW = 64

_ALLOWED = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
	getattr(sqlite3, 'SQLITE_RECURSIVE', 33)}


def _authorize(action, arg1, arg2, _db_name, _source):
	if action == sqlite3.SQLITE_READ:
		if arg1 is not None and arg2 is not None and (arg1.lower(), arg2.lower()) in SECRET_COLUMNS:
			return sqlite3.SQLITE_IGNORE  # reads as NULL
		return sqlite3.SQLITE_OK
	if action in _ALLOWED:
		return sqlite3.SQLITE_OK
	if action == sqlite3.SQLITE_PRAGMA and arg1 and arg1.lower() in READ_PRAGMAS \
			and (arg2 is None or arg1.lower() in PRAGMAS_WITH_ARG):
		return sqlite3.SQLITE_OK
	return sqlite3.SQLITE_DENY


def is_secret(table: str, column: str) -> bool:
	return (table.lower(), column.lower()) in SECRET_COLUMNS


class Viewer:
	"""A read-only connection for one request."""

	def __init__(self, path, user_setting=None):
		uri = 'file:' + str(path).replace('\\', '/').replace('?', '%3f').replace('#', '%23') + '?mode=ro'
		self.conn = sqlite3.connect(uri, uri=True, timeout=10, isolation_level=None, check_same_thread=False)
		self.conn.execute('PRAGMA query_only = ON')
		# The same functions as the server's own connection, which grocy's views use
		self.conn.create_function('regexp', 2, _regexp, deterministic=True)
		self.conn.create_function('ceil', 1, _ceil, deterministic=True)
		self.conn.create_function('grocy_user_setting', 1, user_setting or (lambda key: None))
		self.conn.set_authorizer(_authorize)

	def close(self):
		self.conn.close()

	def _run(self, sql: str, params=(), max_rows: int | None = None):
		"""(columns, rows, truncated, milliseconds), stopping after `seconds`."""
		seconds = SQL_SECONDS
		start = time.monotonic()
		deadline = start + seconds
		self.conn.set_progress_handler(lambda: 1 if time.monotonic() > deadline else 0, 10000)
		try:
			cur = self.conn.execute(sql, params)
			columns = [d[0] for d in cur.description or ()]
			rows = cur.fetchmany(max_rows + 1) if max_rows is not None else cur.fetchall()
		except sqlite3.OperationalError as e:
			if str(e) == 'interrupted':
				raise GrocyError(f'The query took longer than {seconds:g} seconds and was stopped')
			raise GrocyError(_message(e))
		except (sqlite3.DatabaseError, sqlite3.ProgrammingError, sqlite3.Warning) as e:
			raise GrocyError(_message(e))
		finally:
			self.conn.set_progress_handler(None, 0)
		truncated = max_rows is not None and len(rows) > max_rows
		if truncated:
			rows = rows[:max_rows]
		return columns, [[_value(v) for v in r] for r in rows], truncated, round((time.monotonic() - start) * 1000)

	# ------------------------------------------------------------------ browsing

	def objects(self) -> list[dict]:
		"""Tables and views, with columns, and row counts for tables."""
		out = []
		for o in self.conn.execute("SELECT type, name FROM sqlite_master WHERE type IN ('table', 'view') "
				"AND name NOT LIKE 'sqlite\\_%' ESCAPE '\\' ORDER BY name").fetchall():
			kind, name = o
			try:
				quote_ident(name)
			except GrocyError:
				continue  # grocy's names are plain identifiers; skip anything else
			entry = {'name': name, 'type': kind, 'columns': self.columns(name)}
			if kind == 'table':
				entry['rows'] = self.conn.execute(f'SELECT COUNT(*) FROM {quote_ident(name)}').fetchone()[0]
			out.append(entry)
		return out

	def columns(self, name: str) -> list[dict]:
		return [{'name': c[1], 'type': c[2] or None, 'pk': bool(c[5]), 'hidden': is_secret(name, c[1])}
			for c in self.conn.execute(f'PRAGMA table_xinfo({quote_ident(name)})').fetchall() if c[6] in (0, 2, 3)]

	def kind(self, name: str) -> str:
		row = self.conn.execute("SELECT type FROM sqlite_master WHERE type IN ('table', 'view') AND name = ?",
			[name]).fetchone()
		if row is None or name.startswith('sqlite_'):
			raise GrocyError(f'There is no table or view named {name}', 404)
		return row[0]

	def browse(self, name: str, *, filters: list[str], search: str, order: str | None, limit: int, offset: int) -> dict:
		kind = self.kind(name)
		columns = self.columns(name)
		names = [c['name'] for c in columns]
		source = quote_ident(name)

		where, args = build_where(filters)
		for f in filters:  # build_where checks the syntax; the column must exist too
			field = re.match(r'[A-Za-z_][A-Za-z0-9_]*', f)
			if field and field[0] not in names:
				raise GrocyError(f'{name} has no column {field[0]}')
		search = (search or '').strip()
		if search:
			like = '%' + search.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_') + '%'
			where.append('(' + ' OR '.join(f"CAST({quote_ident(c)} AS TEXT) LIKE ? ESCAPE '\\'" for c in names) + ')')
			args += [like] * len(names)
		where_sql = (' WHERE ' + ' AND '.join(where)) if where else ''

		order_sql = ''
		if order:
			col, _, direction = order.partition(':')
			if col not in names:
				raise GrocyError(f'{name} has no column {col}')
			direction = direction.lower() or 'asc'
			if direction not in ('asc', 'desc'):
				raise GrocyError('Sort with column:asc or column:desc')
			order_sql = f' ORDER BY {quote_ident(col)} {direction.upper()}'
		elif kind == 'table' and not self.conn.execute(
				"SELECT 1 FROM sqlite_master WHERE name = ? AND sql LIKE '%WITHOUT ROWID%'", [name]).fetchone():
			order_sql = ' ORDER BY rowid'

		limit = max(1, min(limit, PAGE_MAX))
		offset = max(0, offset)
		_, total_rows, _, _ = self._run(f'SELECT COUNT(*) FROM {source}{where_sql}', args)
		cols, rows, _, ms = self._run(f'SELECT * FROM {source}{where_sql}{order_sql} LIMIT ? OFFSET ?', args + [limit, offset])
		return {
			'name': name, 'type': kind, 'columns': columns, 'rows': rows,
			'total': total_rows[0][0], 'limit': limit, 'offset': offset, 'ms': ms,
		}

	# ------------------------------------------------------------------ SQL

	def sql(self, text: str) -> dict:
		text = (text or '').strip()
		if not text:
			raise GrocyError('Type a query')
		if len(text) > 20000:
			raise GrocyError('The query is too long')
		columns, rows, truncated, ms = self._run(text, max_rows=SQL_MAX_ROWS)
		return {'columns': columns, 'rows': rows, 'truncated': truncated, 'ms': ms}


def _value(v):
	if isinstance(v, bytes):
		return {'blob': len(v), 'hex': v[:BLOB_PREVIEW].hex()}
	return v


def _message(e: Exception) -> str:
	text = str(e)
	if 'not authorized' in text:
		return 'Only reading is allowed here: SELECT, WITH, and informational PRAGMAs'
	if 'one statement at a time' in text:
		return 'Run one statement at a time'
	if 'readonly' in text or 'read-only' in text:
		return 'The database is read-only here'
	return text
