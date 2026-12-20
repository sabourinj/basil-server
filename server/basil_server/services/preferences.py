"""Each user's own preferences, which follow them to every Basil app (table basil_user_preferences,
migration 9010). For now, the menu's order."""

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
