"""grocy's equipment and batteries, turned into custom entities and chores (migration 9014, and Import
from Grocy, which still finds them in grocy).

Basil has no equipment or batteries of its own: custom entities, with their typed fields, pictures and
files, do what equipment did, and chores do what battery reminders did.

* Equipment becomes the custom entity `equipment` (caption "Equipment"): Name, Description (long text) and
  Manual (a file). The instruction manual is copied from grocy's equipmentmanuals files to the custom
  field files (userfiles), where a file field keeps it.
* Batteries become the custom entity `batteries` (caption "Batteries"): Name, Description, Used in, Charge
  interval (days), Last charged (a date) and Charges (how many charge cycles were tracked, undone ones
  left out).
* A battery with a charge interval also gets a chore "Charge <name>", due that many days after it was last
  done, and done last at the last charge. grocy 4 calls this period type daily with period_interval days
  (its migration 0166 turned the old dynamic-regular chores into that).
* grocy's custom fields on equipment and batteries move to the new entity, values and all, after the fields
  above (a field whose name is taken gets "_grocy" added).
* No rows, no entity. A custom entity or chore whose name is taken gets a number added.
* Once item labels exist (migration 9015, so on Import from Grocy, not in 9014 itself): each battery keeps
  its grocy label's code, grcy:b:<battery id>, as its item code, so old stickers still scan, and the Name
  field prints on labels.

Module access: none is stored, so everyone starts at the default, as with any new custom entity.
"""

from __future__ import annotations

import base64
import re
import secrets
from pathlib import Path
from typing import Callable

from .common import now
from .files import VALID_NAME

ENTITY_FIELDS = {
	'equipment': [
		('name', 'Name', 'text-single-line'),
		('description', 'Description', 'text-multi-line'),
		('manual', 'Manual', 'file'),
	],
	'batteries': [
		('name', 'Name', 'text-single-line'),
		('description', 'Description', 'text-multi-line'),
		('used_in', 'Used in', 'text-single-line'),
		('charge_interval_days', 'Charge interval (days)', 'number-integral'),
		('last_charged', 'Last charged', 'date'),
		('charges', 'Charges', 'number-integral'),
	],
}
CAPTIONS = {'equipment': 'Equipment', 'batteries': 'Batteries'}
ICONS = {'equipment': 'fa-solid fa-toolbox', 'batteries': 'fa-solid fa-battery-half'}
# The columns userfields rows carry over (grocy's, and Basil's from migration 9012)
FIELD_COLUMNS = ('caption', 'type', 'show_as_column_in_tables', 'config', 'input_required', 'default_value',
	'scan_barcode', 'lookup')


def _b64(text: str) -> str:
	return base64.b64encode(text.encode('utf-8')).decode('ascii')


def _free_name(db, table: str, wanted: str, sep: str = '') -> str:
	name, n = wanted, 2
	while db.scalar(f'SELECT 1 FROM {table} WHERE name = ?', [name]):
		name, n = f'{wanted}{sep}{n}', n + 1
	return name


def _store_manual(storage: Path, file_name: str, content: bytes) -> str:
	"""Saves a manual among the custom field files. The value a file field takes: "<base64 stored
	name>_<base64 original name>", as the apps write it, with a stored name that's safe in a URL."""
	ext = file_name.rsplit('.', 1)[1] if '.' in file_name else 'bin'
	if not ext.isalnum() or len(ext) > 8:
		ext = 'bin'
	folder = storage / 'userfiles'
	folder.mkdir(parents=True, exist_ok=True)
	while True:
		stored = f'{secrets.token_hex(8)}.{ext.lower()}'
		if not any(c in _b64(stored) for c in '/+') and not (folder / stored).exists():
			break
	(folder / stored).write_bytes(content)
	# grocy names manuals "<random>_<original name>"; show the original
	shown = file_name.split('_', 1)[1] if '_' in file_name.rstrip('_') else file_name
	return f'{_b64(stored)}_{_b64(shown)}'


def convert(db, storage: Path | None, equipment: list[dict], batteries: list[dict], cycles: list[dict],
		fields: list[dict], values: dict, read_manual: Callable[[str], bytes | None]) -> dict:
	"""Adds equipment and batteries to the database as custom entities, and battery chores.

	fields: grocy's userfields rows on 'equipment' and 'batteries'. values: {(entity, str(object id)):
	{field name: value}} for them. read_manual(file name) gives a manual's bytes, or None if it's gone;
	it's saved under storage. The callers remove grocy's tables and rows themselves.

	Returns {'entities': ..., 'objects': ..., 'chores': ..., 'missing_manuals': [names]}.
	"""
	out = {'entities': 0, 'objects': 0, 'chores': 0, 'missing_manuals': []}
	labelled = db.one("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'basil_item_codes'") is not None
	charges: dict[str, list[str]] = {}
	for c in cycles:
		if not int(c.get('undone') or 0) and c.get('tracked_time'):
			charges.setdefault(str(c['battery_id']), []).append(str(c['tracked_time']))

	for key, rows in (('equipment', equipment), ('batteries', batteries)):
		if not rows:
			continue
		entity_name = _free_name(db, 'userentities', key)
		entity_id = db.insert('userentities', {
			'name': entity_name, 'caption': CAPTIONS[key], 'show_in_sidebar_menu': 1, 'icon_css_class': ICONS[key],
		})
		entity = f'userentity-{entity_name}'
		out['entities'] += 1

		# The fields: Basil's, then grocy's custom ones
		field_ids = {}
		taken = set()
		for i, (name, caption, type_) in enumerate(ENTITY_FIELDS[key], start=1):
			field_ids[name] = db.insert('userfields', {
				'entity': entity, 'name': name, 'caption': caption, 'type': type_, 'sort_number': i,
				'show_as_column_in_tables': 1 if name in ('name', 'used_in', 'last_charged') else 0,
				'input_required': 1 if name == 'name' else 0,
				**({'on_label': 1 if name == 'name' else 0} if labelled else {}),
			})
			taken.add(name.lower())
		moved = {}  # grocy's field name -> its name on the entity
		grocy_fields = sorted((f for f in fields if f.get('entity') == key),
			key=lambda f: (f.get('sort_number') is None, f.get('sort_number') or 0, str(f.get('name')).lower()))
		for i, f in enumerate(grocy_fields, start=len(ENTITY_FIELDS[key]) + 1):
			name = f['name']
			while name.lower() in taken:
				name += '_grocy'
			taken.add(name.lower())
			row = {c: f.get(c) for c in FIELD_COLUMNS if f.get(c) is not None}
			row.update({'entity': entity, 'name': name, 'sort_number': i})
			row.setdefault('caption', f['name'])
			field_ids[name] = db.insert('userfields', row)
			moved[f['name']] = name

		def put(object_id, name, value):
			if value is None or value == '':
				return
			db.insert('userfield_values', {'field_id': field_ids[name], 'object_id': str(object_id), 'value': str(value)})

		for r in sorted(rows, key=lambda r: int(r['id'])):
			object_id = db.insert('userobjects', {'userentity_id': entity_id,
				**({'row_created_timestamp': r['row_created_timestamp']} if r.get('row_created_timestamp') else {})})
			out['objects'] += 1
			put(object_id, 'name', r.get('name'))
			put(object_id, 'description', r.get('description'))
			if key == 'equipment':
				manual = r.get('instruction_manual_file_name')
				if manual:
					content = read_manual(manual) if VALID_NAME.match(manual) and '/' not in manual and '\\' not in manual else None
					if content is None or storage is None:
						out['missing_manuals'].append(manual)
					else:
						put(object_id, 'manual', _store_manual(storage, manual, content))
			else:
				done = sorted(charges.get(str(r['id']), []))
				interval = int(r.get('charge_interval_days') or 0)
				last = done[-1] if done else None
				if labelled:
					db.insert('basil_item_codes', {'code': f"grcy:b:{r['id']}", 'userobject_id': object_id})
				put(object_id, 'used_in', r.get('used_in'))
				put(object_id, 'charge_interval_days', interval or None)
				put(object_id, 'last_charged', last[:10] if last else None)
				put(object_id, 'charges', len(done))
				if interval > 0:
					_battery_chore(db, r, interval, last)
					out['chores'] += 1
			for name, value in (values.get((key, str(r['id']))) or {}).items():
				if name in moved:
					put(object_id, moved[name], value)
	return out


def _battery_chore(db, battery: dict, interval: int, last: str | None):
	chore_id = db.insert('chores', {
		'name': _free_name(db, 'chores', f"Charge {battery['name']}", ' '),
		'description': battery.get('used_in') and f"Used in {battery['used_in']}",
		'period_type': 'daily', 'period_interval': interval,
		'assignment_type': 'no-assignment', 'track_date_only': 0, 'rollover': 0,
		'active': 1 if int(battery.get('active', 1) or 0) else 0,
		# Never charged: due from now
		'start_date': last or now(),
	})
	if last:
		db.insert('chores_log', {'chore_id': chore_id, 'tracked_time': last})


# ------------------------------------------------------------------------------- migration 9014

GROCY_TABLES = ('equipment', 'batteries', 'battery_charge_cycles')
GROCY_TABLE_WORD = re.compile(r'\b(equipment|batteries|battery_charge_cycles)\b', re.IGNORECASE)


def drop_grocy_tables(db):
	"""Removes grocy's tables, their views, triggers and custom fields, and grocy's permissions for them."""
	for v in db.query("SELECT name, sql FROM sqlite_master WHERE type = 'view'"):
		if GROCY_TABLE_WORD.search(v['sql'] or ''):
			db.execute(f'DROP VIEW "{v["name"]}"')
	for t in db.query("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name IN ('equipment', 'batteries', 'battery_charge_cycles')"):
		db.execute(f'DROP TRIGGER "{t["name"]}"')
	for table in GROCY_TABLES:
		db.execute(f'DROP TABLE IF EXISTS {table}')
	db.execute("DELETE FROM userfield_values WHERE field_id IN (SELECT id FROM userfields WHERE entity IN ('equipment', 'batteries'))")
	db.execute("DELETE FROM userfields WHERE entity IN ('equipment', 'batteries')")
	ids = [r['id'] for r in db.query(
		"SELECT id FROM permission_hierarchy WHERE name = 'EQUIPMENT' OR name = 'BATTERIES' OR name LIKE 'BATTERIES\\_%' ESCAPE '\\'")]
	if ids:
		marks = ','.join('?' for _ in ids)
		db.execute(f'DELETE FROM user_permissions WHERE permission_id IN ({marks})', ids)
		db.execute(f'DELETE FROM permission_hierarchy WHERE id IN ({marks})', ids)
	if db.scalar("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'basil_module_access'"):
		db.execute("DELETE FROM basil_module_access WHERE module IN ('equipment', 'batteries')")


def migrate_9014(db, storage: Path | None) -> Callable[[], None]:
	"""Converts this database's equipment and batteries, then drops grocy's tables for them.

	Returns what to do once the migration is committed: delete the old manuals, which were copied.
	"""
	equipment = db.query('SELECT * FROM equipment ORDER BY id')
	batteries = db.query('SELECT * FROM batteries ORDER BY id')
	cycles = db.query('SELECT * FROM battery_charge_cycles')
	fields = db.query("SELECT * FROM userfields WHERE entity IN ('equipment', 'batteries')")
	values: dict = {}
	for r in db.query('''SELECT f.entity, v.object_id, f.name, v.value FROM userfield_values v
			JOIN userfields f ON f.id = v.field_id WHERE f.entity IN ('equipment', 'batteries')'''):
		values.setdefault((r['entity'], str(r['object_id'])), {})[r['name']] = r['value']

	manuals = storage / 'equipmentmanuals' if storage is not None else None
	copied = []

	def read_manual(name: str) -> bytes | None:
		p = manuals / name if manuals is not None else None
		if p is None or not p.is_file():
			return None
		copied.append(p)
		return p.read_bytes()

	convert(db, storage, equipment, batteries, cycles, fields, values, read_manual)
	drop_grocy_tables(db)

	def cleanup():
		for p in copied:
			p.unlink(missing_ok=True)
		if manuals is not None and manuals.is_dir() and not any(manuals.iterdir()):
			manuals.rmdir()
	return cleanup
