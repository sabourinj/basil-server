"""A leftover is deleted once it's all eaten (the apps do it). The meals it was planned for keep its picture: it's
copied into userfiles and set as their picture (meal_plan.picture_file_name, migration 9039), which the apps show for
a note before anything else."""

from __future__ import annotations

import shutil

from ..db import Database
from .files import FilesService


def keep_for_planned_meals(db: Database, files: FilesService, product: dict) -> int:
	"""Before [product] (a leftover with a picture) is deleted: its planned meals, notes linked to it or named
	after it, that have no picture of their own get its picture. Returns how many did."""
	if not product.get('leftover') or not product.get('picture_file_name'):
		return 0
	meals = db.query('''SELECT m.id FROM meal_plan m
		WHERE m.type = 'note' AND (m.product_id = ? OR (m.product_id IS NULL AND LOWER(TRIM(m.note)) = LOWER(TRIM(?))))
			AND TRIM(IFNULL(m.picture_file_name, '')) = ''
		''', [product['id'], product.get('name') or ''])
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
	for m in meals:
		db.update('meal_plan', m['id'], {'picture_file_name': name})
	return len(meals)
