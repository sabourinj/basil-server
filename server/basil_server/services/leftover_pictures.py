"""A leftover is deleted once it's all eaten (the apps do it). The meals it was planned for keep its picture: it's
copied into userfiles and set as their Picture field, which the apps show for a note before anything else."""

from __future__ import annotations

import base64
import shutil

from ..db import Database
from .files import FilesService


def _b64(s: str) -> str:
	return base64.b64encode(s.encode('utf-8')).decode('ascii')


def keep_for_planned_meals(db: Database, files: FilesService, product: dict) -> int:
	"""Before [product] (a leftover with a picture) is deleted: its planned meals, notes linked to it or named
	after it, that have no picture of their own get its picture. Returns how many did."""
	if not product.get('leftover') or not product.get('picture_file_name'):
		return 0
	field = db.one("SELECT id FROM userfields WHERE entity = 'meal_plan' AND name = 'picture'")
	if field is None:
		return 0
	meals = db.query('''SELECT m.id FROM meal_plan m
		WHERE m.type = 'note' AND (m.product_id = ? OR (m.product_id IS NULL AND LOWER(TRIM(m.note)) = LOWER(TRIM(?))))
			AND NOT EXISTS (SELECT 1 FROM userfield_values v
				WHERE v.field_id = ? AND v.object_id = CAST(m.id AS TEXT) AND COALESCE(v.value, '') != '')''',
		[product['id'], product.get('name') or '', field['id']])
	if not meals:
		return 0
	name = product['picture_file_name']
	try:
		source = files.path('productpictures', name)
		if not source.exists():
			return 0
		copy = files.path('userfiles', name)
		if not copy.exists():
			shutil.copyfile(source, copy)
	except Exception:  # a picture that can't be kept never stops the delete
		return 0
	value = _b64(name) + '_' + _b64(name)
	for m in meals:
		existing = db.one('SELECT id FROM userfield_values WHERE field_id = ? AND object_id = ?', [field['id'], str(m['id'])])
		if existing:
			db.update('userfield_values', existing['id'], {'value': value})
		else:
			db.insert('userfield_values', {'field_id': field['id'], 'object_id': str(m['id']), 'value': value})
	return len(meals)
