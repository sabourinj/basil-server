"""Recipe requests (migration 9032): someone who can see the recipes asks for one to be made, once each, so a
recipe's count is how many people want it. They stay until one of its meal plan entries is marked done
(a trigger clears them), and anyone can take back their own before then."""

from __future__ import annotations

from ..errors import GrocyError

_ROWS = '''
	SELECT q.recipe_id, COUNT(*) AS count, MAX(q.user_id = :me) AS mine, MAX(q.row_created_timestamp) AS latest,
		GROUP_CONCAT(CASE WHEN q.user_id != :me THEN q.user_id END) AS others
	FROM basil_recipe_requests q
	JOIN recipes r ON r.id = q.recipe_id
	{where}
	GROUP BY q.recipe_id
	ORDER BY count DESC, latest DESC, q.recipe_id
'''


def _name(user: dict, people: list[dict]) -> str:
	"""A person as the apps name them elsewhere (Chores, People fields): their first name; two with the same
	first name add their last initial (Sam K.), and the full last name if that's the same too. No first name:
	the display name, or the username. [people] are the household's people, for the clashes."""
	first = (user.get('first_name') or '').strip()
	if not first:
		return user.get('display_name') or user.get('username') or ''
	last = (user.get('last_name') or '').strip()
	same = [o for o in people if o['id'] != user['id'] and (o.get('first_name') or '').strip().lower() == first.lower()]
	if not same or not last:
		return first
	initial = last[0].upper()
	clash = any((o.get('last_name') or '').strip()[:1].upper() == initial for o in same)
	return f'{first} {last}' if clash else f'{first} {initial}.'


def _names(db) -> dict:
	"""Every user's name by id, checked for clashes against the household's people (not service accounts)."""
	users = db.query('SELECT u.id, u.username, u.first_name, u.last_name, d.display_name, u.service '
		'FROM users u LEFT JOIN users_dto d ON d.id = u.id')
	people = [u for u in users if not u['service']]
	return {u['id']: _name(u, people) for u in users}


def _row(r: dict, names: dict) -> dict:
	others = [names.get(int(i)) for i in (r['others'] or '').split(',') if i]
	return {'recipe_id': r['recipe_id'], 'count': r['count'], 'mine': bool(r['mine']),
		'by': sorted((n for n in others if n), key=str.lower)}


def requests(db, user_id: int) -> dict:
	"""Every requested recipe, most wanted first (then the most recently asked for)."""
	rows = db.query(_ROWS.format(where=''), {'me': user_id})
	names = _names(db) if rows else {}
	return {'requests': [_row(r, names) for r in rows]}


def one(db, recipe_id: int, user_id: int) -> dict:
	"""A recipe's requests: count 0 when it has none."""
	rows = db.query(_ROWS.format(where='WHERE q.recipe_id = :id'), {'me': user_id, 'id': recipe_id})
	return _row(rows[0], _names(db)) if rows else {'recipe_id': recipe_id, 'count': 0, 'mine': False, 'by': []}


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
