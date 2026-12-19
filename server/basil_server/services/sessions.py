"""Sign-in sessions for the admin page, stored in grocy's sessions table the way grocy's
SessionService stores them: only a SHA-256 hash of the token is kept."""

from __future__ import annotations

import datetime as dt
import hashlib
import secrets

from ..db import Database

TOKEN_TYPE_ACCESS = 1  # grocy's SESSION_TOKEN_TYPE_ACCESS
LIFETIME = dt.timedelta(days=10)  # grocy's SESSION_TOKEN_EXPIRATION_SECONDS_ACCESS


def _fmt(t: dt.datetime) -> str:
	return t.strftime('%Y-%m-%d %H:%M:%S')


def _hash(token: str) -> str:
	return hashlib.sha256(token.encode()).hexdigest()


def create(db: Database, user_id: int, client_info: str | None = None) -> str:
	now = dt.datetime.now()
	db.execute('DELETE FROM sessions WHERE expires < ?', [_fmt(now)])
	token = secrets.token_hex(25)
	db.insert('sessions', {
		'user_id': user_id,
		'token_type': TOKEN_TYPE_ACCESS,
		'token_hash': _hash(token),
		'expires': _fmt(now + LIFETIME),
		'last_used': _fmt(now),
		'client_info': (client_info or '')[:200] or None,
	})
	return token


def user_for_token(db: Database, token: str | None) -> dict | None:
	if not token:
		return None
	row = db.one('SELECT * FROM sessions WHERE token_type = ? AND token_hash = ? AND expires > ?',
		[TOKEN_TYPE_ACCESS, _hash(token), _fmt(dt.datetime.now())])
	if row is None:
		return None
	return db.get('users', row['user_id'])


def delete(db: Database, token: str | None):
	if token:
		db.execute('DELETE FROM sessions WHERE token_type = ? AND token_hash = ?', [TOKEN_TYPE_ACCESS, _hash(token)])


def delete_for_user(db: Database, user_id: int, keep: str | None = None):
	"""Signs a user out everywhere (after a password change), optionally keeping one session."""
	if keep:
		db.execute('DELETE FROM sessions WHERE user_id = ? AND token_hash != ?', [user_id, _hash(keep)])
	else:
		db.execute('DELETE FROM sessions WHERE user_id = ?', [user_id])
