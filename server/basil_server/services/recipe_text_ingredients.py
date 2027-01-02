"""A recipe's text-only ingredients (migration 9045): written in the recipe but linked to no product, so no stock
is checked for them. A recipe imported with Gemini keeps here what the household has no product for, rather than
making a product of it. The apps list them with the recipe's ingredients; linking one to a product is adding an
ingredient row for it and saving the list without it.
"""

from __future__ import annotations

from ..errors import GrocyError

MAX_ITEMS = 100
MAX_NAME = 120
MAX_AMOUNT = 60
MAX_NOTE = 200


def _recipe(db, recipe_id):
	if db.get('recipes', recipe_id) is None:
		raise GrocyError('Recipe does not exist', 404)


def read(db, recipe_id) -> dict:
	"""{"ingredients": [{"name", "amount_text", "note"}]}, in order."""
	_recipe(db, recipe_id)
	rows = db.query('SELECT name, amount_text, note FROM basil_recipe_text_ingredients WHERE recipe_id = ? ORDER BY position, id', [recipe_id])
	return {'ingredients': [{'name': r['name'], 'amount_text': r['amount_text'], 'note': r['note']} for r in rows]}


def clean(items) -> list[dict]:
	"""The list as a client sent it: {"name", "amount_text", "note"} each, a blank name dropped."""
	if not isinstance(items, list) or any(not isinstance(g, dict) for g in items):
		raise GrocyError('Give ingredients: a list of {"name", "amount_text", "note"}')
	out = []
	for g in items:
		name = str(g.get('name') or '').strip()
		if not name:
			continue
		amount = str(g.get('amount_text') or '').strip()
		note = str(g.get('note') or '').strip()
		if len(name) > MAX_NAME or len(amount) > MAX_AMOUNT or len(note) > MAX_NOTE:
			raise GrocyError(f'An ingredient\'s name can be at most {MAX_NAME} characters, its amount {MAX_AMOUNT} and its note {MAX_NOTE}')
		out.append({'name': name, 'amount_text': amount or None, 'note': note or None})
	if len(out) > MAX_ITEMS:
		raise GrocyError(f'A recipe can have at most {MAX_ITEMS} text-only ingredients')
	return out


def write(db, recipe_id, items: list[dict]) -> dict:
	"""Replaces the list."""
	_recipe(db, recipe_id)
	db.execute('DELETE FROM basil_recipe_text_ingredients WHERE recipe_id = ?', [recipe_id])
	for n, g in enumerate(items, 1):
		db.insert('basil_recipe_text_ingredients', {'recipe_id': recipe_id, 'position': n, 'name': g['name'],
			'amount_text': g.get('amount_text'), 'note': g.get('note')})
	return read(db, recipe_id)


def copy(db, from_id, to_id):
	db.execute('''INSERT INTO basil_recipe_text_ingredients (recipe_id, position, name, amount_text, note)
		SELECT ?, position, name, amount_text, note FROM basil_recipe_text_ingredients WHERE recipe_id = ? ORDER BY position, id''',
		[to_id, from_id])
