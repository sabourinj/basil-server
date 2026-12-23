"""Userfields. Port of grocy's UserfieldsService."""

from __future__ import annotations

from ..db import Database
from ..errors import GrocyError
from ..spec import exposed_entities
from . import people_field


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


def attach_to_userobjects(db: Database, rows: list[dict]):
	"""Give each userobject row a `userfields` dict of its custom entity's values.

	The values are stored under `userentity-<name>`, not under `userobjects`, so this looks up each row's
	entity and makes one query per entity in the list, not one per row. Every row gets a dict holding every
	field its entity defines (None where unset), the shape `/userfields/userentity-<name>/<id>` returns.
	"""
	entity_ids = {row.get('userentity_id') for row in rows}
	names = {r['id']: r['name'] for r in db.query('SELECT id, name FROM userentities')}
	by_entity: dict = {}
	for entity_id in entity_ids:
		name = names.get(entity_id)
		if name is None:
			by_entity[entity_id] = ({}, {})
			continue
		entity = 'userentity-' + name
		fields = db.query('SELECT name FROM userfields WHERE entity = ? ORDER BY sort_number, name COLLATE NOCASE', [entity])
		defaults = {f['name']: None for f in fields}
		values = get_all_values_by_object(db, entity) if fields else {}
		by_entity[entity_id] = (defaults, values)
	for row in rows:
		defaults, values = by_entity[row.get('userentity_id')]
		row['userfields'] = {**defaults, **values.get(str(row.get('id')), {})}


def set_values(db: Database, entity: str, object_id, values: dict):
	_check(db, entity)
	for key, value in values.items():
		field = db.one('SELECT id, type FROM userfields WHERE entity = ? AND name = ?', [entity, key])
		if field is None:
			raise GrocyError(f'Field {key} is not a valid userfield of the given entity')
		if isinstance(value, bool):
			value = int(value)
		if field['type'] == people_field.TYPE:
			value = people_field.clean(db, value)  # the ids of users, or no one
			if value is None:
				db.execute('DELETE FROM userfield_values WHERE field_id = ? AND object_id = ?', [field['id'], str(object_id)])
				continue
		existing = db.one('SELECT id FROM userfield_values WHERE field_id = ? AND object_id = ?', [field['id'], str(object_id)])
		if existing:
			db.update('userfield_values', existing['id'], {'value': value})
		else:
			db.insert('userfield_values', {'field_id': field['id'], 'object_id': str(object_id), 'value': value})
