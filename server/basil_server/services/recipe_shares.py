"""Recipes shared as public links (migration 9043, sabourinj/Basil#36).

Sharing a recipe gives it a token, a random UUID, and the link /share/<token> shows its card to anyone who has
it, without signing in: routers/web.py serves the page, which reads GET /api/basil/shared/<token> and the
picture beside it. Stopping sharing deletes the token, so the old link answers 404 from then on; sharing again
makes a new one.

What a shared recipe shows is only what its card needs: the name, picture, servings, ingredients with their
amounts and units, and the steps. Never stock, prices, who asked for it, the meal plan or any other recipe.
"""

from __future__ import annotations

import uuid

from ..errors import GrocyError
from . import recipe_steps, recipe_text_ingredients

# The page at the server's own address; the public address (Config.public_url) goes in front of it
PAGE = '/share/'


def _shareable(db, recipe_id) -> dict:
	"""The recipe, if it can be shared: a normal recipe, not a meal plan day's or week's."""
	recipe = db.get('recipes', recipe_id)
	if recipe is None or (recipe.get('type') or 'normal') != 'normal':
		raise GrocyError('Recipe does not exist', 404)
	return recipe


def state(db, config, recipe_id) -> dict:
	"""{"shared", "token", "path", "url"}: url is the whole link when the server knows its public address."""
	_shareable(db, recipe_id)
	token = db.scalar('SELECT token FROM basil_recipe_shares WHERE recipe_id = ?', [recipe_id])
	if not token:
		return {'shared': False, 'token': None, 'path': None, 'url': None}
	path = PAGE + token
	base = (config.public_url or '').rstrip('/')
	return {'shared': True, 'token': token, 'path': path, 'url': base + path if base else None}


def share(db, config, recipe_id, user_id) -> dict:
	"""Shares the recipe, once: sharing it again gives the same link."""
	_shareable(db, recipe_id)
	if not db.scalar('SELECT 1 FROM basil_recipe_shares WHERE recipe_id = ?', [recipe_id]):
		db.insert('basil_recipe_shares', {'recipe_id': recipe_id, 'token': str(uuid.uuid4()), 'created_by': user_id})
	return state(db, config, recipe_id)


def revoke(db, config, recipe_id) -> dict:
	"""Stops sharing: the link stops working. Sharing again makes a new one."""
	_shareable(db, recipe_id)
	db.execute('DELETE FROM basil_recipe_shares WHERE recipe_id = ?', [recipe_id])
	return state(db, config, recipe_id)


def recipe_for(db, token) -> dict | None:
	"""The shared recipe's row, or None for a token that isn't (or is no longer) a share."""
	token = str(token or '').strip().lower()
	try:
		uuid.UUID(token)
	except ValueError:
		return None
	row = db.one('''SELECT r.* FROM basil_recipe_shares s JOIN recipes r ON r.id = s.recipe_id
		WHERE s.token = ? AND IFNULL(r.type, 'normal') = 'normal\'''', [token])
	return row


def _factor(db, product_id, from_qu, to_qu) -> float:
	if not to_qu or from_qu == to_qu:
		return 1.0
	f = db.scalar('''SELECT factor FROM cache__quantity_unit_conversions_resolved
		WHERE product_id = ? AND from_qu_id = ? AND to_qu_id = ?''', [product_id, from_qu, to_qu])
	try:
		return float(f) if f else 1.0
	except (TypeError, ValueError):
		return 1.0


def public(db, recipe: dict) -> dict:
	"""What the shared card shows: amounts are for the recipe's own servings (base_servings), in the unit each
	ingredient was given in, as Basil's apps show them."""
	rows = db.query('''SELECT rp.amount, rp.qu_id, rp.note, rp.ingredient_group, rp.variable_amount,
			p.id AS product_id, p.name AS product_name, p.qu_id_stock, qu.name AS unit, qu.name_plural AS unit_plural
		FROM recipes_pos rp
		JOIN products p ON p.id = rp.product_id
		LEFT JOIN quantity_units qu ON qu.id = rp.qu_id
		WHERE rp.recipe_id = ?
		ORDER BY rp.id''', [recipe['id']])
	ingredients = []
	for r in rows:
		try:
			amount = float(r['amount'] or 0) * _factor(db, r['product_id'], r['qu_id_stock'], r['qu_id'])
		except (TypeError, ValueError):
			amount = 0.0
		ingredients.append({
			'name': r['product_name'],
			'amount': round(amount, 4),
			'unit': r['unit'],
			'unit_plural': r['unit_plural'] or r['unit'],
			# Written as it should read ("a pinch", "to taste"): shown instead of the amount, never scaled
			'amount_text': (r['variable_amount'] or '').strip() or None,
			'note': (r['note'] or '').strip() or None,
			'group': (r['ingredient_group'] or '').strip() or None,
		})
	# Text-only ingredients (9045), after the stocked ones: as written, never scaled
	for g in recipe_text_ingredients.read(db, recipe['id'])['ingredients']:
		ingredients.append({'name': g['name'], 'amount': 0.0, 'unit': None, 'unit_plural': None,
			'amount_text': g['amount_text'], 'note': g['note'], 'group': None})
	try:
		servings = float(recipe.get('base_servings') or 1) or 1.0
	except (TypeError, ValueError):
		servings = 1.0
	return {
		'name': recipe['name'],
		'servings': servings,
		'picture': bool(recipe.get('picture_file_name')),
		'ingredients': ingredients,
		'steps': recipe_steps.read(db, recipe['id'])['steps'],
	}
