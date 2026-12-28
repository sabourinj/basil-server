"""Activity (Basil's own): what's happened across the household, newest first, read from the logs the
server already keeps. Each entry says what happened in words the apps show as they are ("Added Milk",
"Did Take out the trash"), a detail line, when, who and how they were connected.

Sources, and who sees each: someone sees a module's entries when they manage it (Manage, services/module_access.py),
and an admin sees them all, as well as the admin ones (people, keys, devices, sign-ins).

	products   New products, made however (basil_product_review), never a parent; needs_review while waiting
	           (never for a leftover, made from a meal)
	stock      stock_log: added, used, thrown out, opened, moved, corrected, edited, made; one entry a transaction
	shopping   items put on a shopping list, and lists made
	recipes    recipes added, cooked (stock_log with a recipe), asked for (basil_recipe_requests)
	meal_plan  what was planned, for which day
	chores     chores done or skipped (chores_log), and chores added
	entity:N   a custom entity's items added, and its log fields' entries (basil_field_log)
	admin      people added, API keys made, devices paired, sign-ins

Who and how come from the row itself where it says (stock_log.user_id, chores_log.done_by_user_id) and from
basil_activity_origin (migration 9035), which the server fills from then on for every row it adds: older rows
show who where the table knows, and no "how".

Pages run back in time: `before` is the last entry's cursor ("at|id"), and `next` gives the following one.
"""

from __future__ import annotations

import re
from datetime import datetime

from ..db import Database
from ..errors import GrocyError
from . import field_log, module_access, product_review
from .recipe_requests import _names

PAGE = 100
LIMIT_MAX = 200
SPARE = 20  # rows read past a page from each source, for entries sharing a moment

SOURCES = (
	('products', 'New products', 'stock'),
	('stock', 'Stock', 'stock'),
	('shopping', 'Shopping', 'shopping_list'),
	('recipes', 'Recipes', 'recipes'),
	('meal_plan', 'Meal plan', 'meal_plan'),
	('chores', 'Chores', 'chores'),
)
ADMIN = 'admin'

_CURSOR = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\|(.{1,64})$')


# ------------------------------------------------------------------------------------------------ who sees what

def sources(ctx) -> list[dict]:
	"""The sources this caller may see, in the order the apps show them as filters."""
	flags = {m[0]: m[2] for m in module_access.MODULES}

	def manages(module: str) -> bool:
		flag = flags.get(module)
		if flag and not ctx.config[flag]:
			return False
		return ctx.users.module_level(module) == 'manage'

	out = [{'id': sid, 'label': label} for sid, label, module in SOURCES if manages(module)]
	for e in ctx.db.query('SELECT id, name, caption FROM userentities ORDER BY COALESCE(caption, name) COLLATE NOCASE'):
		key = module_access.entity_module(e['id'])
		if manages(key):
			out.append({'id': key, 'label': e.get('caption') or e['name']})
	if ctx.users.is_admin():
		out.append({'id': ADMIN, 'label': 'Admin'})
	return out


# ------------------------------------------------------------------------------------------------ words

def _num(v) -> str:
	v = float(v or 0)
	return str(int(v)) if v == int(v) else f'{v:.2f}'.rstrip('0').rstrip('.')


def _amount(v, unit: str | None, units: str | None, signed: bool = False) -> str:
	n = abs(float(v or 0))
	word = (unit if n == 1 else (units or unit)) or ''
	sign = ('+' if float(v or 0) > 0 else '−') if signed and float(v or 0) else ''
	return f'{sign}{_num(n)} {word}'.strip()


def _day(stamp: str | None) -> str:
	try:
		d = datetime.strptime(str(stamp)[:10], '%Y-%m-%d')
	except (TypeError, ValueError):
		return ''
	return f'{d:%a}, {d:%b} {d.day}'


def _join(*parts) -> str:
	return ' · '.join(str(p) for p in parts if p)


def _entry(source: str, key: str, at, text: str, detail: str = '', user_id=None, **extra) -> dict:
	return {'id': key, 'source': source, 'at': at, 'text': text, 'detail': detail or None, 'user_id': user_id,
		'via': None, 'undone': False, **extra}


# ------------------------------------------------------------------------------------------------ sources

def _stock(db: Database, upto: str, n: int, locations: dict) -> list[dict]:
	"""stock_log, one entry for each transaction and product; a move shows where to, an edit its new entry."""
	rows = db.query('''SELECT MIN(l.id) AS row_id, MAX(l.row_created_timestamp) AS at, l.transaction_type AS type,
			l.product_id, l.transaction_id, SUM(l.amount) AS amount, MAX(l.spoiled) AS spoiled, MAX(l.undone) AS undone,
			MAX(l.user_id) AS user_id, MAX(l.location_id) AS location_id,
			COALESCE(p.name, d.name) AS product, qu.name AS unit, qu.name_plural AS units
		FROM stock_log l LEFT JOIN products p ON p.id = l.product_id
			LEFT JOIN basil_removed_products d ON d.id = l.product_id AND p.id IS NULL  -- e.g. a leftover, once eaten (9036)
			LEFT JOIN quantity_units qu ON qu.id = COALESCE(p.qu_id_stock, d.qu_id_stock)
		WHERE l.recipe_id IS NULL AND l.transaction_type NOT IN ('transfer_from', 'stock-edit-old')
			AND l.row_created_timestamp <= ?
		GROUP BY COALESCE(l.transaction_id, 'row' || l.id), l.transaction_type, l.product_id
		ORDER BY at DESC LIMIT ?''', [upto, n])
	out = []
	for r in rows:
		name = r['product'] or 'a product that was deleted'
		amount = _amount(r['amount'], r['unit'], r['units'])
		where = locations.get(r['location_id'])
		t = r['type']
		if t == 'purchase':
			text, detail = f'Added {name}', _join(amount, where)
		elif t == 'consume':
			text, detail = (f'Threw out {name}' if r['spoiled'] else f'Used {name}'), amount
		elif t == 'product-opened':
			text, detail = f'Opened {name}', amount
		elif t == 'transfer_to':
			text, detail = f'Moved {name}', f'{amount} to {where}' if where else amount
		elif t == 'inventory-correction':
			text, detail = f'Corrected {name}', _join(_amount(r['amount'], r['unit'], r['units'], signed=True), where)
		elif t == 'stock-edit-new':
			text, detail = f'Edited an entry of {name}', _join(amount, where)
		elif t == 'self-production':
			text, detail = f'Made {name}', _join(amount, where)
		else:
			text, detail = f'{t} {name}', amount
		out.append(_entry('stock', f'stock_log:{r["row_id"]}', r['at'], text, detail, r['user_id'], undone=bool(r['undone']),
			product_id=r['product_id'], transaction_id=r['transaction_id'], _origin=('stock_log', r['row_id'])))
	return out


def _products(db: Database, upto: str, n: int, groups: dict) -> list[dict]:
	rows = db.query('''SELECT r.product_id, r.created AS at, r.created_by, r.created_via, r.reviewed, p.name, p.brand,
			p.product_group_id, p.leftover
		FROM basil_product_review r JOIN products p ON p.id = r.product_id
		WHERE COALESCE(p.no_own_stock, 0) = 0 AND r.created <= ?
		ORDER BY r.created DESC, r.product_id DESC LIMIT ?''', [upto, n])
	out = []
	for r in rows:
		e = _entry('products', f'product:{r["product_id"]}', r['at'], f'Created {r["name"]}',
			_join(r['brand'], groups.get(r['product_group_id'])), r['created_by'], product_id=r['product_id'],
			needs_review=r['reviewed'] is None and not r['leftover'])
		e['via'] = r['created_via']
		out.append(e)
	return out


def _shopping(db: Database, upto: str, n: int) -> list[dict]:
	out = []
	for r in db.query('''SELECT s.id, s.row_created_timestamp AS at, s.note, s.amount, s.done, s.product_id, p.name AS product,
			l.name AS list, COALESCE(qs.name, qp.name) AS unit, COALESCE(qs.name_plural, qp.name_plural) AS units
		FROM shopping_list s LEFT JOIN products p ON p.id = s.product_id LEFT JOIN shopping_lists l ON l.id = s.shopping_list_id
			LEFT JOIN quantity_units qs ON qs.id = s.qu_id LEFT JOIN quantity_units qp ON qp.id = p.qu_id_purchase
		WHERE s.row_created_timestamp <= ? ORDER BY s.row_created_timestamp DESC, s.id DESC LIMIT ?''', [upto, n]):
		what = r['product'] or (r['note'] or '').strip() or 'an item'
		amount = _amount(r['amount'], r['unit'], r['units']) if r['product_id'] else ''
		out.append(_entry('shopping', f'shopping_list:{r["id"]}', r['at'], f'Put {what} on {r["list"] or "the shopping list"}',
			_join(amount, 'Checked off' if r['done'] else ''), product_id=r['product_id'], _origin=('shopping_list', r['id'])))
	for r in db.query('SELECT id, name, row_created_timestamp AS at FROM shopping_lists WHERE row_created_timestamp <= ? '
			'ORDER BY row_created_timestamp DESC, id DESC LIMIT ?', [upto, n]):
		out.append(_entry('shopping', f'shopping_lists:{r["id"]}', r['at'], f'Made the list {r["name"]}',
			_origin=('shopping_lists', r['id'])))
	return out


def _recipes(db: Database, upto: str, n: int) -> list[dict]:
	out = []
	for r in db.query("SELECT id, name, row_created_timestamp AS at FROM recipes WHERE type = 'normal' AND row_created_timestamp <= ? "
			'ORDER BY row_created_timestamp DESC, id DESC LIMIT ?', [upto, n]):
		out.append(_entry('recipes', f'recipes:{r["id"]}', r['at'], f'Added the recipe {r["name"]}', recipe_id=r['id'],
			_origin=('recipes', r['id'])))
	for r in db.query('''SELECT MIN(l.id) AS row_id, MAX(l.row_created_timestamp) AS at, l.recipe_id, COUNT(DISTINCT l.product_id) AS n,
			MAX(l.user_id) AS user_id, MAX(l.undone) AS undone, r.name
		FROM stock_log l LEFT JOIN recipes r ON r.id = l.recipe_id
		WHERE l.recipe_id IS NOT NULL AND l.transaction_type = 'consume' AND l.row_created_timestamp <= ?
		GROUP BY COALESCE(l.transaction_id, 'row' || l.id), l.recipe_id ORDER BY at DESC LIMIT ?''', [upto, n]):
		used = f"Used {r['n']} {'ingredient' if r['n'] == 1 else 'ingredients'}"
		out.append(_entry('recipes', f'cooked:{r["row_id"]}', r['at'], f'Cooked {r["name"] or "a recipe that was deleted"}', used,
			r['user_id'], undone=bool(r['undone']), recipe_id=r['recipe_id'], _origin=('stock_log', r['row_id'])))
	for r in db.query('''SELECT q.recipe_id, q.user_id, q.row_created_timestamp AS at, r.name FROM basil_recipe_requests q
		JOIN recipes r ON r.id = q.recipe_id WHERE q.row_created_timestamp <= ?
		ORDER BY q.row_created_timestamp DESC LIMIT ?''', [upto, n]):
		out.append(_entry('recipes', f'request:{r["recipe_id"]}:{r["user_id"]}', r['at'], f'Asked for {r["name"]}',
			user_id=r['user_id'], recipe_id=r['recipe_id']))
	return out


def _meal_plan(db: Database, upto: str, n: int) -> list[dict]:
	out = []
	for r in db.query('''SELECT m.id, m.row_created_timestamp AS at, m.day, m.type, m.note, r.name AS recipe,
			COALESCE(p.name, d.name) AS product, s.name AS section
		FROM meal_plan m LEFT JOIN recipes r ON r.id = m.recipe_id LEFT JOIN products p ON p.id = m.product_id
			LEFT JOIN basil_removed_products d ON d.id = m.product_id AND p.id IS NULL
			LEFT JOIN meal_plan_sections s ON s.id = m.section_id
		WHERE m.row_created_timestamp <= ? ORDER BY m.row_created_timestamp DESC, m.id DESC LIMIT ?''', [upto, n]):
		what = {'recipe': r['recipe'], 'product': r['product']}.get(r['type']) or (r['note'] or '').strip() or 'a meal'
		out.append(_entry('meal_plan', f'meal_plan:{r["id"]}', r['at'], f'Planned {what}',
			_join(_day(r['day']) and f'For {_day(r["day"])}', (r['section'] or '').strip()), _origin=('meal_plan', r['id'])))
	return out


def _chores(db: Database, upto: str, n: int) -> list[dict]:
	out = []
	for r in db.query('''SELECT l.id, l.row_created_timestamp AS at, l.tracked_time, l.done_by_user_id, l.skipped, l.undone, c.name
		FROM chores_log l LEFT JOIN chores c ON c.id = l.chore_id
		WHERE l.row_created_timestamp <= ? ORDER BY l.row_created_timestamp DESC, l.id DESC LIMIT ?''', [upto, n]):
		name = r['name'] or 'a chore that was deleted'
		when = _day(r['tracked_time']) if str(r['tracked_time'] or '')[:10] != str(r['at'] or '')[:10] else ''
		out.append(_entry('chores', f'chores_log:{r["id"]}', r['at'], f'Skipped {name}' if r['skipped'] else f'Did {name}',
			when and f'For {when}', r['done_by_user_id'], undone=bool(r['undone']), _origin=('chores_log', r['id'])))
	for r in db.query('SELECT id, name, row_created_timestamp AS at FROM chores WHERE row_created_timestamp <= ? '
			'ORDER BY row_created_timestamp DESC, id DESC LIMIT ?', [upto, n]):
		out.append(_entry('chores', f'chores:{r["id"]}', r['at'], f'Added the chore {r["name"]}', _origin=('chores', r['id'])))
	return out


def _item_names(db: Database, entity: dict, ids: list) -> dict:
	"""An item's name: its first text field's value, by the order the fields are shown in."""
	if not ids:
		return {}
	f = db.one("SELECT id FROM userfields WHERE entity = ? AND type IN ('text-single-line', 'text-multi-line') "
		'ORDER BY sort_number, name COLLATE NOCASE LIMIT 1', ['userentity-' + entity['name']])
	if not f:
		return {}
	rows = db.query('SELECT object_id, value FROM userfield_values WHERE field_id = ? AND object_id IN (%s)' % ','.join('?' * len(ids)),
		[f['id'], *[str(i) for i in ids]])
	return {str(r['object_id']): (r['value'] or '').strip() for r in rows if (r['value'] or '').strip()}


def _entity(db: Database, entity: dict, upto: str, n: int) -> list[dict]:
	key = module_access.entity_module(entity['id'])
	out = []
	items = db.query('SELECT id, row_created_timestamp AS at FROM userobjects WHERE userentity_id = ? AND row_created_timestamp <= ? '
		'ORDER BY row_created_timestamp DESC, id DESC LIMIT ?', [entity['id'], upto, n])
	logs = db.query('''SELECT l.id, l.object_id, l.user_id, l.logged_by, l.amount, l.at AS happened, l.row_created_timestamp AS at,
			f.caption, f.name, f.log
		FROM basil_field_log l JOIN userfields f ON f.id = l.field_id
		WHERE f.entity = ? AND l.row_created_timestamp <= ? ORDER BY l.row_created_timestamp DESC, l.id DESC LIMIT ?''',
		['userentity-' + entity['name'], upto, n])
	names = _item_names(db, entity, [r['id'] for r in items] + [r['object_id'] for r in logs])
	for r in items:
		out.append(_entry(key, f'userobjects:{r["id"]}', r['at'], f'Added {names.get(str(r["id"])) or "an item"}', object_id=r['id'],
			_origin=('userobjects', r['id'])))
	people = _names(db) if logs else {}
	for r in logs:
		unit = (field_log.setting(r) or {}).get('unit') or ''
		caption = r['caption'] or r['name']
		for_whom = people.get(r['user_id']) if r['user_id'] and r['user_id'] != r['logged_by'] else None
		out.append(_entry(key, f'field_log:{r["id"]}', r['at'], f'Logged {_num(r["amount"])}{" " + unit if unit else ""}' + ('' if unit and unit.lower() == caption.lower() else f' of {caption}'),
			_join(names.get(str(r['object_id'])), for_whom and f'For {for_whom}'), r['logged_by'] or r['user_id'],
			object_id=r['object_id'], _origin=('basil_field_log', r['id'])))
	return out


def _admin(db: Database, upto: str, n: int, names: dict) -> list[dict]:
	out = []
	for r in db.query('SELECT id, row_created_timestamp AS at, service FROM users WHERE row_created_timestamp <= ? '
			'ORDER BY row_created_timestamp DESC, id DESC LIMIT ?', [upto, n]):
		out.append(_entry(ADMIN, f'users:{r["id"]}', r['at'], f'Added {names.get(r["id"]) or "a person"}',
			'A service account' if r['service'] else '', _origin=('users', r['id'])))
	for r in db.query('''SELECT k.id, k.row_created_timestamp AS at, k.description, k.user_id FROM api_keys k
		WHERE k.row_created_timestamp <= ? AND NOT EXISTS (SELECT 1 FROM basil_devices d WHERE d.api_key_id = k.id)
		ORDER BY k.row_created_timestamp DESC, k.id DESC LIMIT ?''', [upto, n]):
		owner = names.get(r['user_id'])
		out.append(_entry(ADMIN, f'api_keys:{r["id"]}', r['at'], f'Made the API key {(r["description"] or "").strip() or "with no name"}',
			owner and f'For {owner}', _origin=('api_keys', r['id']), _user_fallback=r['user_id']))
	for r in db.query('SELECT id, row_created_timestamp AS at, name, kind, user_id FROM basil_devices WHERE row_created_timestamp <= ? '
			'ORDER BY row_created_timestamp DESC, id DESC LIMIT ?', [upto, n]):
		kind = product_review.DEVICE_NAMES.get(r['kind'], 'A device')
		out.append(_entry(ADMIN, f'basil_devices:{r["id"]}', r['at'], f'Paired {r["name"] or kind}', kind,
			_origin=('basil_devices', r['id']), _user_fallback=r['user_id']))
	for r in db.query('SELECT id, row_created_timestamp AS at, user_id, client_info FROM sessions WHERE row_created_timestamp <= ? '
			'ORDER BY row_created_timestamp DESC, id DESC LIMIT ?', [upto, n]):
		out.append(_entry(ADMIN, f'sessions:{r["id"]}', r['at'], 'Signed in', (r['client_info'] or '').strip()[:80], r['user_id']))
	return out


# ------------------------------------------------------------------------------------------------ the feed

def clean_query(sources_param: str | None, before: str | None, limit) -> tuple[set | None, tuple | None, int]:
	wanted = None
	if sources_param is not None and sources_param.strip():
		wanted = {s.strip() for s in sources_param.split(',') if s.strip()}
	cursor = None
	if before:
		m = _CURSOR.match(before)
		if not m:
			raise GrocyError('before must be the "next" an earlier page gave', 400)
		cursor = (m.group(1), m.group(2))
	try:
		n = PAGE if limit in (None, '') else int(limit)
	except (TypeError, ValueError):
		raise GrocyError('limit must be a number', 400)
	if not 1 <= n <= LIMIT_MAX:
		raise GrocyError(f'limit must be 1 to {LIMIT_MAX}', 400)
	return wanted, cursor, n


def feed(ctx, wanted: set | None = None, cursor: tuple | None = None, limit: int = PAGE) -> dict:
	db = ctx.db
	allowed = sources(ctx)
	if not allowed:
		raise GrocyError("You don't have access to see Activity: it needs Manage on a module", 403)
	pick = [s['id'] for s in allowed if wanted is None or s['id'] in wanted]
	upto = cursor[0] if cursor else '9999-12-31 23:59:59'
	n = limit + SPARE
	names = _names(db)
	entries: list[dict] = []
	locations = groups = None
	for sid in pick:
		if sid in ('stock', 'products') and locations is None:
			locations = {r['id']: r['name'] for r in db.query('SELECT id, name FROM locations')}
			groups = {r['id']: r['name'] for r in db.query('SELECT id, name FROM product_groups')}
		if sid == 'stock':
			entries += _stock(db, upto, n, locations)
		elif sid == 'products':
			entries += _products(db, upto, n, groups)
		elif sid == 'shopping':
			entries += _shopping(db, upto, n)
		elif sid == 'recipes':
			entries += _recipes(db, upto, n)
		elif sid == 'meal_plan':
			entries += _meal_plan(db, upto, n)
		elif sid == 'chores':
			entries += _chores(db, upto, n)
		elif sid == ADMIN:
			entries += _admin(db, upto, n, names)
		elif sid.startswith('entity:'):
			e = db.get('userentities', sid.split(':', 1)[1])
			if e:
				entries += _entity(db, e, upto, n)
	if cursor:
		entries = [e for e in entries if (str(e['at']), e['id']) < cursor]
	entries.sort(key=lambda e: (str(e['at']), e['id']), reverse=True)
	more = len(entries) > limit
	page = entries[:limit]
	_who(db, page, names)
	last = page[-1] if page else None
	waiting = product_review.count(db) if ctx.users.module_level('stock') == 'manage' else None
	return {'sources': allowed, 'items': page, 'next': f"{last['at']}|{last['id']}" if more and last else None, 'waiting': waiting}


def _who(db: Database, page: list[dict], names: dict) -> None:
	"""Fills in who and how from basil_activity_origin, where the row itself didn't say, and everyone's name."""
	wanted: dict[str, list] = {}
	for e in page:
		o = e.get('_origin')
		if o:
			wanted.setdefault(o[0], []).append(o[1])
	found = {}
	for source, ids in wanted.items():
		for r in db.query('SELECT row_id, user_id, via FROM basil_activity_origin WHERE source = ? AND row_id IN (%s)' % ','.join('?' * len(ids)),
				[source, *ids]):
			found[(source, r['row_id'])] = r
	for e in page:
		o = found.get(e.pop('_origin', None))
		fallback = e.pop('_user_fallback', None)
		if o:
			e['user_id'] = e['user_id'] or o['user_id']
			e['via'] = e['via'] or o['via']
		e['user_id'] = e['user_id'] or fallback
		e['user_name'] = names.get(e['user_id']) if e['user_id'] else None
