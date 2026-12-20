"""Each user's own preferences, which follow them to every Basil app (table basil_user_preferences,
migrations 9010 and 9011): the menu's order, and the screen the apps open to."""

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
