"""A meal plan entry's Instructions, AI Generated and Picture (migration 9039): columns of meal_plan rather than custom fields.

The Basil apps plan a meal idea as a note with its steps, whether Gemini came up with it and its picture. grocy has
no such columns, so the apps kept them in meal_plan custom fields they made on connecting. Here they're columns, and
apps that see the `meal_fields` feature use them and make no custom fields:
* meal_plan.instructions        the meal's steps, as text
* meal_plan.ai_generated        1 when Basil's meal ideas came up with it
* meal_plan.picture_file_name   the picture's file name in the userfiles group, as recipes.picture_file_name names one
                                in recipepictures (served at /api/files/userfiles/<base64 name>)

The migration copies what the custom fields hold into the columns. The fields and their values stay, untouched, as
9003 and 9009 left the product fields. Import from Grocy fills the columns the same way (grocy_import.py,
NATIVE_FIELDS).
"""

from __future__ import annotations

import base64
import binascii

# column: (custom field name, caption, the field types that count), a field counting when it's on meal_plan and
# named or captioned so (any case), the name winning
FIELDS = {
	'instructions': ('instructions', 'instructions', ('text-single-line', 'text-multi-line')),
	'ai_generated': ('ai_generated', 'ai generated', ('checkbox',)),
	'picture_file_name': ('picture', 'picture', ('image', 'file')),
}
TRUE_VALUES = ('1', 'true', 'yes', 'on')


def userfile_name(value) -> str | None:
	"""The file name a file or image custom field's value names. grocy keeps the base64 stored name, then an
	underscore and the base64 name to download it as (the apps' pictures), or the base64 stored name alone."""
	encoded = str(value or '').strip().split('_', 1)[0]
	if not encoded:
		return None
	try:
		name = base64.b64decode(encoded + '=' * (-len(encoded) % 4), validate=True).decode('utf-8').strip()
	except (binascii.Error, UnicodeDecodeError, ValueError):
		return None
	return name if name and '/' not in name and '\\' not in name else None


def column_value(column: str, raw):
	"""A custom field's value as [column] holds it, or None to leave the column as it is."""
	if column == 'picture_file_name':
		return userfile_name(raw)
	value = str(raw or '').strip()
	if column == 'ai_generated':
		return 1 if value.lower() in TRUE_VALUES else None
	return value or None


def find_field(fields: list[dict], column: str) -> dict | None:
	"""The meal_plan custom field among [fields] that holds [column], if any."""
	name, caption, types = FIELDS[column]
	candidates = [f for f in fields if f.get('entity') == 'meal_plan' and f.get('type') in types]
	for key, wanted in (('name', name), ('caption', caption)):
		for f in candidates:
			if str(f.get(key) or '').strip().lower() == wanted:
				return f
	return None


def migrate_9039(db):
	"""Adds the columns and copies the custom fields' values into them."""
	db.execute('ALTER TABLE meal_plan ADD COLUMN instructions TEXT')
	db.execute('ALTER TABLE meal_plan ADD COLUMN ai_generated TINYINT NOT NULL DEFAULT 0 CHECK(ai_generated IN (0, 1))')
	db.execute('ALTER TABLE meal_plan ADD COLUMN picture_file_name TEXT')
	fields = db.query("SELECT id, entity, name, caption, type FROM userfields WHERE entity = 'meal_plan' ORDER BY id")
	ids = {r['id'] for r in db.query('SELECT id FROM meal_plan')}
	for column in FIELDS:
		field = find_field(fields, column)
		if field is None:
			continue
		for v in db.query('SELECT object_id, value FROM userfield_values WHERE field_id = ?', [field['id']]):
			value = column_value(column, v['value'])
			try:
				entry = int(v['object_id'])
			except (TypeError, ValueError):
				continue
			if value is not None and entry in ids:
				db.execute(f'UPDATE meal_plan SET {column} = ? WHERE id = ?', [value, entry])
