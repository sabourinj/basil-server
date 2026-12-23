"""Log fields on custom entities (migration 9024): a number field whose value is the total of its entries,
each with who, when and how much: minutes a kid read, times a tool was used.

A field's log setting is {"unit": "minutes", "step": 20}: what one entry counts, and how much + logs. The
field's value is kept as the total of its entries, so grocy and other clients still see a number. A field made
into a log keeps what it held: each item's value becomes a first entry with no one's name on it.
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from ..db import Database
from ..errors import GrocyError
from . import userfields

NUMBER_TYPES = ('number-integral', 'number-decimal')


def clean_setting(raw) -> str | None:
	"""The setting as saved: its JSON text, or None to make the field a plain number again."""
	if raw in (None, '', 'null'):
		return None
	if isinstance(raw, str):
		try:
			raw = json.loads(raw)
		except ValueError:
			raise GrocyError('log must be JSON: {"unit": "minutes", "step": 20}')
	if not isinstance(raw, dict):
		raise GrocyError('log must be {"unit": "minutes", "step": 20}')
	unit = str(raw.get('unit') or '').strip()[:24]
	step = raw.get('step', 1)
	if isinstance(step, bool) or not isinstance(step, (int, float)) or not 0 < step <= 100000:
		raise GrocyError('A log\'s step must be a number above 0')
	return json.dumps({'unit': unit, 'step': _num(step)})


def setting(field: dict) -> dict | None:
	try:
		v = json.loads(field.get('log') or 'null')
	except ValueError:
		return None
	return v if isinstance(v, dict) else None


def check_type(body: dict, current: dict | None = None):
	"""A log counts: only a number field can be one."""
	row = {**(current or {}), **body}
	if row.get('log') and row.get('type') not in NUMBER_TYPES:
		raise GrocyError('Only a number field can be a log')


def _num(v):
	v = float(v)
	return int(v) if v.is_integer() else round(v, 4)


def field(db: Database, field_id) -> dict:
	f = db.get('userfields', field_id)
	if f is None or not setting(f):
		raise GrocyError('No such log field', 404)
	if not str(f['entity']).startswith('userentity-'):
		raise GrocyError('No such log field', 404)
	return f


def entity_id(db: Database, f: dict) -> int | None:
	row = db.one('SELECT id FROM userentities WHERE name = ?', [f['entity'][len('userentity-'):]])
	return row['id'] if row else None


def _check_item(db: Database, f: dict, object_id):
	row = db.get('userobjects', object_id)
	if row is None or row.get('userentity_id') != entity_id(db, f):
		raise GrocyError('No such item', 404)


def _total(db: Database, f: dict, object_id) -> int | float:
	"""Adds up the item's entries and keeps the field's value to that."""
	total = _num(db.scalar('SELECT COALESCE(SUM(amount), 0) FROM basil_field_log WHERE field_id = ? AND object_id = ?',
		[f['id'], str(object_id)]) or 0)
	userfields.set_values(db, f['entity'], object_id, {f['name']: str(total)})
	return total


def seed(db: Database, f: dict):
	"""A field just made a log keeps what each item held, as a first entry with no one's name on it."""
	if not setting(f) or db.scalar('SELECT COUNT(*) FROM basil_field_log WHERE field_id = ?', [f['id']]):
		return
	for r in db.query('SELECT object_id, value FROM userfield_values WHERE field_id = ?', [f['id']]):
		try:
			amount = float(str(r['value']).strip())
		except (TypeError, ValueError):
			continue
		if amount:
			db.insert('basil_field_log', {'field_id': f['id'], 'object_id': str(r['object_id']), 'user_id': None,
				'amount': amount, 'note': 'Before the log'})


def forget_item(db: Database, entity_name: str, object_id):
	db.execute('DELETE FROM basil_field_log WHERE object_id = ? AND field_id IN (SELECT id FROM userfields WHERE entity = ?)',
		[str(object_id), 'userentity-' + entity_name])


def forget_field(db: Database, field_id):
	db.execute('DELETE FROM basil_field_log WHERE field_id = ?', [field_id])


def _when(raw) -> str:
	if raw in (None, ''):
		return datetime.now().strftime('%Y-%m-%d %H:%M:%S')
	s = str(raw).strip().replace('T', ' ')
	if re.fullmatch(r'\d{4}-\d{2}-\d{2}', s):
		s += ' 12:00:00'
	elif re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}', s):
		s += ':00'
	try:
		datetime.strptime(s[:19], '%Y-%m-%d %H:%M:%S')
	except ValueError:
		raise GrocyError('at must be a date and time, YYYY-MM-DD HH:MM:SS')
	return s[:19]


def people(db: Database) -> list[dict]:
	return [{'id': u['id'], 'name': (u['first_name'] or '').strip() or u['username']}
		for u in db.query('SELECT id, username, first_name FROM users WHERE service = 0 ORDER BY id')]


def _entry(r: dict) -> dict:
	return {'id': r['id'], 'field_id': r['field_id'], 'object_id': r['object_id'], 'user_id': r['user_id'],
		'amount': _num(r['amount']), 'at': r['at'], 'note': r['note'] or None}


def add(db: Database, f: dict, object_id, body: dict, by: int) -> dict:
	_check_item(db, f, object_id)
	user = body.get('user_id', by)
	if user is not None:
		if isinstance(user, bool) or not isinstance(user, int) or db.get('users', user) is None:
			raise GrocyError('user_id must be one of the users')
	amount = body.get('amount', setting(f).get('step', 1))
	if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount == 0 or abs(amount) > 1e9:
		raise GrocyError('amount must be a number other than 0')
	if f['type'] == 'number-integral' and not float(amount).is_integer():
		raise GrocyError('This log counts whole numbers')
	note = str(body.get('note') or '').strip()[:500] or None
	new_id = db.insert('basil_field_log', {'field_id': f['id'], 'object_id': str(object_id), 'user_id': user,
		'amount': amount, 'at': _when(body.get('at')), 'note': note, 'logged_by': by})
	return {'entry': _entry(db.get('basil_field_log', new_id)), 'total': _total(db, f, object_id)}


def remove(db: Database, entry_id) -> tuple[dict, dict]:
	"""Deletes an entry: (its field, {object_id, total})."""
	r = db.get('basil_field_log', entry_id)
	if r is None:
		raise GrocyError('No such entry', 404)
	f = field(db, r['field_id'])
	db.execute('DELETE FROM basil_field_log WHERE id = ?', [entry_id])
	return f, {'object_id': r['object_id'], 'total': _total(db, f, r['object_id'])}


def entries(db: Database, entity_row: dict, object_id=None, since=None) -> dict:
	"""An entity's log fields, its people and the entries, newest first, of one item or all."""
	fields = [f for f in db.query('SELECT * FROM userfields WHERE entity = ? ORDER BY sort_number, name COLLATE NOCASE',
		['userentity-' + entity_row['name']]) if setting(f)]
	out = {'fields': [{'id': f['id'], 'name': f['name'], 'caption': f['caption'] or f['name'], **setting(f)} for f in fields],
		'people': people(db), 'entries': []}
	if not fields:
		return out
	sql = 'SELECT * FROM basil_field_log WHERE field_id IN (%s)' % ','.join('?' * len(fields))
	params: list = [f['id'] for f in fields]
	if object_id is not None:
		sql += ' AND object_id = ?'
		params.append(str(object_id))
	if since:
		sql += ' AND at >= ?'
		params.append(_when(since))
	out['entries'] = [_entry(r) for r in db.query(sql + ' ORDER BY at DESC, id DESC', params)]
	return out
