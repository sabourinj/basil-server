"""Each user's own preferences, which follow them to every Basil app (table basil_user_preferences,
migrations 9010, 9011 and 9013): the menu's order, the screen the apps open to, and how lists are shown."""

from __future__ import annotations

import json

from ..db import Database
from ..errors import GrocyError

MAX_ITEMS = 100
MAX_ID = 64


def nav_order(db: Database, user_id: int) -> list[str]:
	"""The user's menu order, or [] for the default. Apps drop ids they don't show and add the rest
	at the end, so this never needs to list every item."""
	raw = db.scalar('SELECT nav_order FROM basil_user_preferences WHERE user_id = ?', [user_id])
	try:
		items = json.loads(raw) if raw else []
	except ValueError:
		return []
	return [i for i in items if isinstance(i, str)] if isinstance(items, list) else []


def clean_nav_order(items) -> list[str]:
	if not isinstance(items, list) or len(items) > MAX_ITEMS:
		raise GrocyError(f'items must be a list of at most {MAX_ITEMS} ids')
	out = []
	for item in items:
		if not isinstance(item, str) or not item.strip() or len(item) > MAX_ID:
			raise GrocyError(f'Each item must be an id of 1 to {MAX_ID} characters')
		if item not in out:
			out.append(item.strip())
	return out


def set_nav_order(db: Database, user_id: int, items: list[str]) -> None:
	"""Saves the order; an empty list goes back to the default."""
	if not items:
		db.execute('UPDATE basil_user_preferences SET nav_order = NULL WHERE user_id = ?', [user_id])
		return
	db.execute('''INSERT INTO basil_user_preferences (user_id, nav_order) VALUES (?, ?)
		ON CONFLICT(user_id) DO UPDATE SET nav_order = excluded.nav_order,
		row_updated_timestamp = datetime('now', 'localtime')''', [user_id, json.dumps(items)])


def start_screen(db: Database, user_id: int) -> str | None:
	"""The menu item the user's apps open to ("stock", "entity/3", ...), or None for each app's own
	default. An app falls back to its default when the user can't open that item (any more)."""
	return db.scalar('SELECT start_screen FROM basil_user_preferences WHERE user_id = ?', [user_id]) or None


def clean_start_screen(screen) -> str | None:
	if screen is None or screen == '':
		return None
	if not isinstance(screen, str) or not screen.strip() or len(screen.strip()) > MAX_ID:
		raise GrocyError(f'screen must be an id of 1 to {MAX_ID} characters, or null')
	return screen.strip()


def set_start_screen(db: Database, user_id: int, screen: str | None) -> None:
	"""Saves it; None goes back to the default."""
	if screen is None:
		db.execute('UPDATE basil_user_preferences SET start_screen = NULL WHERE user_id = ?', [user_id])
		return
	db.execute('''INSERT INTO basil_user_preferences (user_id, start_screen) VALUES (?, ?)
		ON CONFLICT(user_id) DO UPDATE SET start_screen = excluded.start_screen,
		row_updated_timestamp = datetime('now', 'localtime')''', [user_id, screen])


STOCK_SORTS = ('smart', 'due', 'purchased', 'name')
CHORES_VIEWS = ('when', 'person')
ENTITY_VIEWS = ('list', 'grid', 'tiles')
PLAN_DAYS = (1, 3, 5, 7)


def views(db: Database, user_id: int) -> dict:
	"""{"stock_sort", "stock_view", "chores_view", "chores_mine", "plan_days", "entities": {"3": "list"}}: null
	(or no entry) means the apps' default; chores_mine is false unless set."""
	row = db.one('SELECT stock_sort, stock_view, chores_view, chores_mine, plan_days FROM basil_user_preferences WHERE user_id = ?', [user_id]) or {}
	entities = {str(r['userentity_id']): r['view'] for r in db.query(
		'SELECT userentity_id, view FROM basil_entity_views WHERE user_id = ? ORDER BY userentity_id', [user_id])}
	return {'stock_sort': row.get('stock_sort'), 'stock_view': row.get('stock_view'), 'chores_view': row.get('chores_view'),
		'chores_mine': bool(row.get('chores_mine')), 'plan_days': row.get('plan_days'), 'entities': entities}


def clean_views(body) -> dict:
	"""The parts of a PUT that are present, checked. A key left out stays as it is; null resets it, and in
	"entities" a null view resets that entity."""
	if not isinstance(body, dict):
		raise GrocyError('Send {"stock_sort", "stock_view", "chores_view", "chores_mine", "plan_days", "entities"}, any of them')
	out = {}
	# Stock's view takes the same three as a custom list's
	for key, allowed in (('stock_sort', STOCK_SORTS), ('stock_view', ENTITY_VIEWS), ('chores_view', CHORES_VIEWS)):
		if key in body:
			if body[key] is not None and body[key] not in allowed:
				raise GrocyError(f'{key} must be one of {", ".join(allowed)}, or null')
			out[key] = body[key]
	if 'chores_mine' in body:
		if not isinstance(body['chores_mine'], bool):
			raise GrocyError('chores_mine must be true or false')
		out['chores_mine'] = 1 if body['chores_mine'] else 0
	if 'plan_days' in body:
		days = body['plan_days']
		if days is not None and (isinstance(days, bool) or days not in PLAN_DAYS):
			raise GrocyError('plan_days must be 1, 3, 5 or 7, or null')
		out['plan_days'] = days
	if 'entities' in body:
		entities = body['entities']
		if not isinstance(entities, dict) or len(entities) > MAX_ITEMS:
			raise GrocyError('entities maps custom entity ids to a view')
		clean = {}
		for k, v in entities.items():
			if not str(k).isdigit() or (v is not None and v not in ENTITY_VIEWS):
				raise GrocyError(f'entities maps custom entity ids to {", ".join(ENTITY_VIEWS)}, or null')
			clean[int(k)] = v
		out['entities'] = clean
	return out


def set_views(db: Database, user_id: int, views: dict) -> None:
	cols = [k for k in ('stock_sort', 'stock_view', 'chores_view', 'chores_mine', 'plan_days') if k in views]
	if cols:
		db.execute('INSERT OR IGNORE INTO basil_user_preferences (user_id) VALUES (?)', [user_id])
		db.execute('UPDATE basil_user_preferences SET ' + ', '.join(f'{c} = ?' for c in cols) +
			", row_updated_timestamp = datetime('now', 'localtime') WHERE user_id = ?", [views[c] for c in cols] + [user_id])
	for entity_id, view in views.get('entities', {}).items():
		if view is None:
			db.execute('DELETE FROM basil_entity_views WHERE user_id = ? AND userentity_id = ?', [user_id, entity_id])
		elif db.scalar('SELECT 1 FROM userentities WHERE id = ?', [entity_id]):
			db.execute('''INSERT INTO basil_entity_views (user_id, userentity_id, view) VALUES (?, ?, ?)
				ON CONFLICT(user_id, userentity_id) DO UPDATE SET view = excluded.view''', [user_id, entity_id, view])
