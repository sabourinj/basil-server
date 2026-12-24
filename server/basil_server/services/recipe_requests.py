"""Recipe requests (migration 9032): someone who can see the recipes asks for one to be made, once each, so a
recipe's count is how many people want it. They stay until one of its meal plan entries is marked done
(a trigger clears them), and anyone can take back their own before then."""

from __future__ import annotations

from ..errors import GrocyError

_ROWS = '''
	SELECT q.recipe_id, COUNT(*) AS count, MAX(q.user_id = :me) AS mine, MAX(q.row_created_timestamp) AS latest,
		GROUP_CONCAT(CASE WHEN q.user_id != :me THEN u.display_name END, '\x1f') AS names
	FROM basil_recipe_requests q
	JOIN recipes r ON r.id = q.recipe_id
	LEFT JOIN users_dto u ON u.id = q.user_id
	{where}
	GROUP BY q.recipe_id
	ORDER BY count DESC, latest DESC, q.recipe_id
'''


def _row(r: dict) -> dict:
	names = sorted((r['names'] or '').split('\x1f'), key=str.lower) if r['names'] else []
	return {'recipe_id': r['recipe_id'], 'count': r['count'], 'mine': bool(r['mine']), 'by': [n for n in names if n]}


def requests(db, user_id: int) -> dict:
	"""Every requested recipe, most wanted first (then the most recently asked for)."""
	return {'requests': [_row(r) for r in db.query(_ROWS.format(where=''), {'me': user_id})]}


def one(db, recipe_id: int, user_id: int) -> dict:
	"""A recipe's requests: count 0 when it has none."""
	rows = db.query(_ROWS.format(where='WHERE q.recipe_id = :id'), {'me': user_id, 'id': recipe_id})
	return _row(rows[0]) if rows else {'recipe_id': recipe_id, 'count': 0, 'mine': False, 'by': []}


def _recipe(db, recipe_id: int):
	if not db.query("SELECT 1 FROM recipes WHERE id = ? AND type = 'normal'", [recipe_id]):
		raise GrocyError('Recipe does not exist', 404)


def request(db, recipe_id: int, user_id: int) -> dict:
	"""Asks for it, once: asking again changes nothing."""
	_recipe(db, recipe_id)
	db.execute('INSERT OR IGNORE INTO basil_recipe_requests (recipe_id, user_id) VALUES (?, ?)', [recipe_id, user_id])
	return one(db, recipe_id, user_id)


def withdraw(db, recipe_id: int, user_id: int) -> dict:
	"""Takes back the caller's own request; others' stay."""
	_recipe(db, recipe_id)
	db.execute('DELETE FROM basil_recipe_requests WHERE recipe_id = ? AND user_id = ?', [recipe_id, user_id])
	return one(db, recipe_id, user_id)
