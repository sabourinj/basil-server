"""API keys, stored in grocy's api_keys table. Port of grocy's ApiKeyService, plus listing."""

from __future__ import annotations

import datetime as dt
import secrets

from ..db import Database

KEY_TYPE_DEFAULT = 'default'
KEY_TYPE_CALENDAR_ICAL = 'special-purpose-calendar-ical'
NEVER_EXPIRES = '2999-12-31 23:59:59'


def _now() -> str:
	return dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def new_key() -> str:
	# Same shape as grocy's: bin2hex(random_bytes(24)) = 48 hex characters
	return secrets.token_hex(24)


def create_key(db: Database, user_id: int, description: str | None = None, key_type: str = KEY_TYPE_DEFAULT,
		expires: str = NEVER_EXPIRES, key: str | None = None) -> dict:
	key = key or new_key()
	key_id = db.insert('api_keys', {
		'api_key': key,
		'user_id': user_id,
		'expires': expires,
		'key_type': key_type,
		'description': description,
	})
	return db.get('api_keys', key_id)


def ensure_key(db: Database, key: str, user_id: int, description: str) -> bool:
	"""Makes sure a given key exists (e.g. one set in the add-on's options). True if it was added."""
	if db.one('SELECT id FROM api_keys WHERE api_key = ?', [key]):
		return False
	create_key(db, user_id, description, key=key)
	return True


def list_keys(db: Database, user_id: int | None = None) -> list[dict]:
	sql = '''SELECT k.id, k.description, k.user_id, u.username, k.key_type, k.expires, k.last_used,
			k.row_created_timestamp, substr(k.api_key, 1, 6) || '…' AS api_key_preview
		FROM api_keys k LEFT JOIN users u ON u.id = k.user_id'''
	if user_id is None:
		return db.query(sql + ' ORDER BY k.id')
	return db.query(sql + ' WHERE k.user_id = ? ORDER BY k.id', [user_id])


def revoke_key(db: Database, key_id: int) -> bool:
	return db.execute('DELETE FROM api_keys WHERE id = ?', [key_id]).rowcount > 0


def user_for_key(db: Database, key: str | None, key_type: str = KEY_TYPE_DEFAULT) -> dict | None:
	"""The user owning a valid, unexpired key of the given type, recording its use."""
	if not key:
		return None
	row = db.one('SELECT * FROM api_keys WHERE api_key = ? AND expires > ? AND key_type = ?', [key, _now(), key_type])
	if row is None:
		return None

	# Recording last_used must not change the database's modification time, which
	# /system/db-changed-time reports. Only write it once a minute to keep GETs cheap.
	last = row.get('last_used')
	stale = True
	if last:
		try:
			stale = (dt.datetime.now() - dt.datetime.strptime(last, '%Y-%m-%d %H:%M:%S')).total_seconds() > 60
		except ValueError:
			pass
	if stale:
		mtime = db.changed_time()
		db.update('api_keys', row['id'], {'last_used': _now()})
		db.restore_changed_time(mtime)

	return db.get('users', row['user_id'])
