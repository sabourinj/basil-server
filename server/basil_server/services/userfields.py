"""Userfields. Port of grocy's UserfieldsService."""

from __future__ import annotations

from ..db import Database
from ..errors import GrocyError
from ..spec import exposed_entities


def entities(db: Database) -> list[str]:
	names = list(exposed_entities())
	names += ['userentity-' + r['name'] for r in db.query('SELECT name FROM userentities ORDER BY name COLLATE NOCASE')]
	names.append('users')
	return sorted(names)


def _check(db: Database, entity: str):
	if entity not in entities(db):
		raise GrocyError('Entity does not exist or is not exposed')


def get_fields(db: Database, entity: str) -> list[dict]:
	_check(db, entity)
	return db.query('SELECT * FROM userfields WHERE entity = ? ORDER BY sort_number, name COLLATE NOCASE', [entity])


def get_values(db: Database, entity: str, object_id) -> dict:
	"""{field name: value or None} for every field of the entity."""
	fields = get_fields(db, entity)
	values = {r['name']: r['value'] for r in db.query(
		'SELECT name, value FROM userfield_values_resolved WHERE entity = ? AND object_id = ?', [entity, str(object_id)])}
	return {f['name']: values.get(f['name']) for f in fields}


def get_all_values_by_object(db: Database, entity: str) -> dict:
	_check(db, entity)
	data: dict = {}
	for r in db.query('SELECT object_id, name, value FROM userfield_values_resolved WHERE entity = ?', [entity]):
		data.setdefault(str(r['object_id']), {})[r['name']] = r['value']
	return data


def set_values(db: Database, entity: str, object_id, values: dict):
	_check(db, entity)
	for key, value in values.items():
		field = db.one('SELECT id FROM userfields WHERE entity = ? AND name = ?', [entity, key])
		if field is None:
			raise GrocyError(f'Field {key} is not a valid userfield of the given entity')
		if isinstance(value, bool):
			value = int(value)
		existing = db.one('SELECT id FROM userfield_values WHERE field_id = ? AND object_id = ?', [field['id'], str(object_id)])
		if existing:
			db.update('userfield_values', existing['id'], {'value': value})
		else:
			db.insert('userfield_values', {'field_id': field['id'], 'object_id': str(object_id), 'value': value})
