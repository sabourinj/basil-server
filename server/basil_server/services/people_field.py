"""A custom field of people (type "user", feature "user_fields"): its value is the ids of one or more of the
household's users, comma-separated ("1,3"), so an item can name who it belongs to by who they are, not by a
name typed in. Some day this is what row-level access could go by.

A field changed into one keeps what it held where it can: each value is split into names ("Ana, Ben",
"Ana and Ben") and each name matched to a user by first name, username, last name or full name. A name that
matches no one, or more than one, is dropped; preview() says which those are before the change is made.
A field changed from one back to text or a list holds the people's names instead."""

from __future__ import annotations

import re

from ..db import Database
from ..errors import GrocyError

TYPE = 'user'

_SPLIT = re.compile(r'\s*(?:,|;|/|&|\+|\n|\band\b)\s*', re.IGNORECASE)


def _norm(s) -> str:
	return re.sub(r'\s+', ' ', str(s or '')).strip().lower()


def name_of(u: dict) -> str:
	return (u.get('first_name') or '').strip() or u['username']


def _users(db: Database) -> list[dict]:
	return db.query('SELECT id, username, first_name, last_name FROM users ORDER BY id')


def _keys(u: dict) -> set[str]:
	first, last = _norm(u.get('first_name')), _norm(u.get('last_name'))
	keys = {_norm(u['username']), first, last, f'{first} {last}'.strip()}
	keys.discard('')
	return keys


def match(db: Database, value) -> tuple[list[int], list[str]]:
	"""The people a value names, in its order, and the names in it that match no one (or more than one). A
	service account (a device, an integration) isn't a person, so no name matches one."""
	if value is None or str(value).strip() == '':
		return [], []
	users = db.query('SELECT id, username, first_name, last_name FROM users WHERE service = 0 ORDER BY id')
	ids: list[int] = []
	unmatched: list[str] = []
	for piece in _SPLIT.split(str(value)):
		piece = piece.strip()
		if not piece:
			continue
		if piece.isdigit() and any(u['id'] == int(piece) for u in users):
			found = [int(piece)]  # already an id (a field changed back and forth)
		else:
			found = [u['id'] for u in users if _norm(piece) in _keys(u)]
		if len(found) == 1:
			if found[0] not in ids:
				ids.append(found[0])
		else:
			unmatched.append(piece)
	return ids, unmatched


def names(db: Database, value) -> str:
	"""A people field's value as it reads: "Ana, Ben"."""
	ids = ids_of(value)
	if not ids:
		return ''
	by_id = {u['id']: name_of(u) for u in _users(db)}
	return ', '.join(by_id[i] for i in ids if i in by_id)


def ids_of(value) -> list[int]:
	return [int(p) for p in str(value or '').split(',') if p.strip().isdigit()]


def preview(db: Database, field_id) -> dict:
	"""What changing the field into a people field would keep: how many items name someone, and the names
	that match no one."""
	f = db.get('userfields', field_id)
	if f is None:
		raise GrocyError('No such field', 404)
	kept, unmatched = 0, []
	for r in db.query('SELECT value FROM userfield_values WHERE field_id = ?', [field_id]):
		ids, missed = match(db, r['value'])
		kept += 1 if ids else 0
		for name in missed:
			if name not in unmatched:
				unmatched.append(name)
	return {'kept': kept, 'unmatched': unmatched}


def clean(db: Database, value):
	"""A people field's value as saved: the ids of users, comma-separated, or None for no one."""
	if value is None or value == '':
		return None
	if isinstance(value, (list, tuple)):
		parts = [str(v) for v in value]
	else:
		parts = [p.strip() for p in str(value).split(',') if p.strip()]
	ids: list[int] = []
	for p in parts:
		if not p.isdigit() or db.get('users', int(p)) is None:
			raise GrocyError(f'{p} is not one of the users')
		if int(p) not in ids:
			ids.append(int(p))
	return ','.join(map(str, ids)) or None


def convert(db: Database, field_id, old_type: str | None, new_type: str | None):
	"""A field changed into a people field, or out of one, keeps what it held where it can."""
	if old_type == new_type or TYPE not in (old_type, new_type):
		return
	rows = db.query('SELECT id, value FROM userfield_values WHERE field_id = ?', [field_id])
	if new_type == TYPE:
		for r in rows:
			ids, _ = match(db, r['value'])
			if ids:
				db.update('userfield_values', r['id'], {'value': ','.join(map(str, ids))})
			else:
				db.execute('DELETE FROM userfield_values WHERE id = ?', [r['id']])
		return
	for r in rows:
		text = names(db, r['value'])
		if text:
			db.update('userfield_values', r['id'], {'value': text})
		else:
			db.execute('DELETE FROM userfield_values WHERE id = ?', [r['id']])


def forget_user(db: Database, user_id: int):
	"""A deleted user is taken out of every people field."""
	for r in db.query("SELECT v.id, v.value FROM userfield_values v JOIN userfields f ON f.id = v.field_id WHERE f.type = ?", [TYPE]):
		ids = ids_of(r['value'])
		if user_id not in ids:
			continue
		rest = [i for i in ids if i != user_id]
		if rest:
			db.update('userfield_values', r['id'], {'value': ','.join(map(str, rest))})
		else:
			db.execute('DELETE FROM userfield_values WHERE id = ?', [r['id']])
