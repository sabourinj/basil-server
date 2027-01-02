"""Adding products below their minimum to a shopping list: one setting for the whole household, set on the admin
page and kept in basil-settings.json, so the rule runs the same whoever changes stock (sabourinj/Basil#73).

grocy keeps it per user (user_settings "shopping_list_auto_add_below_min_stock_amount" and "..._list_id"), so which
list got what depended on who made the change. Basil answers those two keys from the household setting, and
refuses to change them there: the admin page sets them.

A server from before this keeps what was set per user until the admin page saves the setting: the first user who
had it on gives the household its value.
"""

from __future__ import annotations

ENABLED = 'shopping_auto_add_below_min'
LIST_ID = 'shopping_auto_add_list_id'

GROCY_ENABLED = 'shopping_list_auto_add_below_min_stock_amount'
GROCY_LIST_ID = 'shopping_list_auto_add_below_min_stock_amount_list_id'
GROCY_KEYS = (GROCY_ENABLED, GROCY_LIST_ID)

MESSAGE = ("Adding products below their minimum to a shopping list is set for the whole household, "
	"on Basil Server's admin page")


def _truthy(v) -> bool:
	if isinstance(v, str):
		return v.strip().lower() not in ('', '0', 'false')
	return bool(v)


def _list_id(v) -> int:
	try:
		return int(v) if int(v) > 0 else 1
	except (TypeError, ValueError):
		return 1


def settings(config, db) -> dict:
	"""{"enabled", "list_id"}: the household's setting."""
	saved = config.server_settings()
	if ENABLED in saved:
		return {'enabled': bool(saved[ENABLED]), 'list_id': _list_id(saved.get(LIST_ID))}
	# Not saved yet: what the first user with it on had set
	for row in db.query('SELECT user_id, value FROM user_settings WHERE key = ? ORDER BY user_id', [GROCY_ENABLED]):
		if _truthy(row['value']):
			listed = db.one('SELECT value FROM user_settings WHERE user_id = ? AND key = ?', [row['user_id'], GROCY_LIST_ID])
			return {'enabled': True, 'list_id': _list_id(listed['value'] if listed else 1)}
	return {'enabled': False, 'list_id': 1}


def save(config, enabled: bool, list_id: int):
	config.save_server_settings({ENABLED: bool(enabled), LIST_ID: _list_id(list_id)})


def grocy_value(config, db, key: str):
	"""What grocy's user setting [key] reads as: the household's setting."""
	s = settings(config, db)
	return s['enabled'] if key == GROCY_ENABLED else s['list_id']


def from_grocy(values: dict) -> tuple[bool, int] | None:
	"""The household setting from a grocy account's user settings, or None when they don't say."""
	if GROCY_ENABLED not in values:
		return None
	return _truthy(values.get(GROCY_ENABLED)), _list_id(values.get(GROCY_LIST_ID))
