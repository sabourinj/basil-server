"""The tools /mcp offers (routers/mcp.py): the household's stock, shopping list, meal plan, recipes, chores and
Activity, in the words someone would ask about them.

Each tool takes names where the apps take ids, since an assistant knows "milk", not product 12, and finds the
one meant (resolve). Changes go through the same functions as the grocy routes the apps call, so they're
checked, logged and undone the same way, and the caller's module levels apply as they do in the apps. Reads
check View themselves: on the grocy routes that's done by URL (deps._check_module_read), which /mcp doesn't have.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Callable

from ..context import Ctx
from ..errors import GrocyError
from . import activity, module_access, recipe_steps, school_menus
from .common import is_iso_date, today
from .people_field import name_of
from .stock import StockService


class ToolError(Exception):
	"""A tool's own refusal: a name that matches nothing or several things, a missing argument. Shown to the
	assistant as the tool's answer, marked as an error, so it can ask or try again. `candidates` are the rows
	a name could have meant."""

	def __init__(self, message: str, candidates: list | None = None):
		super().__init__(message)
		self.candidates = candidates or []


@dataclass
class Tool:
	name: str
	title: str
	description: str
	params: dict  # property name -> JSON Schema
	required: tuple
	run: Callable
	read_only: bool = True
	destructive: bool = False

	def schema(self) -> dict:
		return {
			'name': self.name,
			'title': self.title,
			'description': self.description,
			'inputSchema': {'type': 'object', 'properties': self.params, 'required': list(self.required),
				'additionalProperties': False},
			'annotations': {'title': self.title, 'readOnlyHint': self.read_only,
				'destructiveHint': self.destructive, 'idempotentHint': self.read_only, 'openWorldHint': False},
		}


TOOLS: dict[str, Tool] = {}


def tool(name: str, title: str, description: str, params: dict | None = None, required=(), read_only=True, destructive=False):
	def add(fn):
		TOOLS[name] = Tool(name, title, description, params or {}, tuple(required), fn, read_only, destructive)
		return fn
	return add


# ------------------------------------------------------------------------------------------------ helpers

def _norm(s) -> str:
	return re.sub(r'\s+', ' ', str(s or '')).strip().lower()


def num(v):
	"""An amount as a person writes it: 2, not 2.0; 0.333, not 0.33333333."""
	if v is None:
		return None
	f = round(float(v), 3)
	return int(f) if f == int(f) else f


def _can(ctx: Ctx, module: str, level: str = 'view') -> bool:
	return module_access.at_least(ctx.users.module_level(module), level)


def _id_of(value) -> int | None:
	if isinstance(value, bool):
		return None
	if isinstance(value, int):
		return value
	s = str(value).strip().lstrip('#')
	return int(s) if s.isdigit() else None


def resolve(rows: list[dict], wanted, kind: str, label: Callable[[dict], str] | None = None, partial: bool = True) -> dict:
	"""The one row `wanted` means: its id, or its whole name in any case. With `partial`, also the only name
	containing it. Tools that change things don't take part of a name ("egg" isn't Eggplant): they list the
	names containing it, as for several equal names, and the assistant picks one by id."""
	label = label or (lambda r: r['name'])
	if wanted is None or str(wanted).strip() == '':
		raise ToolError(f'Say which {kind}')
	wanted_id = _id_of(wanted)
	if wanted_id is not None:
		for r in rows:
			if r['id'] == wanted_id:
				return r
	q = _norm(wanted)
	exact = [r for r in rows if _norm(r.get('name')) == q]
	if len(exact) == 1:
		return exact[0]
	found = exact or [r for r in rows if q in _norm(r.get('name'))]
	if len(found) == 1 and (partial or exact):
		return found[0]
	if not found:
		raise ToolError(f'No {kind} is called "{wanted}"')
	listed = '; '.join(f'{label(r)} (id {r["id"]})' for r in found[:15])
	more = f' and {len(found) - 15} more' if len(found) > 15 else ''
	if exact:
		raise ToolError(f'{len(found)} {kind}s are called "{wanted}": {listed}. Pass the id of the one meant.', found)
	raise ToolError(f'No {kind} is called "{wanted}", but {len(found)} {"has" if len(found) == 1 else "have"} it in '
		f'{"its" if len(found) == 1 else "their"} name: {listed}{more}. Pass the id of the one meant.', found)


def _product_label(r: dict) -> str:
	return r['name'] + (f" ({r['brand']})" if r.get('brand') else '')


def _products(ctx: Ctx, active_only: bool = True) -> list[dict]:
	return ctx.db.query('SELECT * FROM products' + (' WHERE active = 1' if active_only else '') + ' ORDER BY name')


def _product(ctx: Ctx, wanted, partial: bool = False) -> dict:
	return resolve(_products(ctx), wanted, 'product', _product_label, partial)


def _units(ctx: Ctx) -> dict:
	return {u['id']: u for u in ctx.db.query('SELECT id, name, name_plural FROM quantity_units')}


def unit_name(units: dict, qu_id, amount=None) -> str | None:
	u = units.get(qu_id)
	if not u:
		return None
	if amount is not None and float(amount) != 1 and u.get('name_plural'):
		return u['name_plural']
	return u['name']


def _amount(units: dict, amount, qu_id) -> str:
	unit = unit_name(units, qu_id, amount)
	return f'{num(amount)} {unit}' if unit else str(num(amount))


def _location(ctx: Ctx, wanted, partial: bool = True) -> dict:
	return resolve(ctx.db.query('SELECT id, name FROM locations ORDER BY name'), wanted, 'location', partial=partial)


def _date(value, what: str) -> str:
	if value in (None, ''):
		return None
	s = str(value).strip()
	if s.lower() == 'today':
		return today()
	if s.lower() == 'tomorrow':
		return (dt.date.today() + dt.timedelta(days=1)).isoformat()
	if not is_iso_date(s):
		raise ToolError(f'{what} must be a date like 2026-12-24')
	return s


def _users(ctx: Ctx) -> dict:
	return {u['id']: name_of(u) for u in ctx.db.query('SELECT id, username, first_name FROM users')}


def _stock_amounts(ctx: Ctx) -> dict:
	return {r['product_id']: r for r in ctx.db.query('SELECT * FROM stock_current')}


def _stock_now(ctx: Ctx, product_id: int) -> float:
	row = ctx.db.one('SELECT amount FROM stock_current WHERE product_id = ?', [product_id])
	return num(row['amount']) if row else 0


def _transaction_id(rows) -> str | None:
	return rows[0].get('transaction_id') if isinstance(rows, list) and rows else None


# ------------------------------------------------------------------------------------------------ stock

@tool('find_products', 'Find products',
	"Search the household's products by name, brand or barcode. Gives each one's id, how much is in stock and "
	'its unit. Use it to find the exact product before changing stock or the shopping list when a name is unclear.',
	{'query': {'type': 'string', 'description': 'Part of a name or brand, or a barcode'},
	 'limit': {'type': 'integer', 'description': 'At most this many; 25 without', 'minimum': 1, 'maximum': 100}},
	required=('query',))
def find_products(ctx: Ctx, query: str, limit: int = 25):
	q = _norm(query)
	if not q:
		raise ToolError('Say what to look for')
	by_barcode = {r['product_id'] for r in ctx.db.query('SELECT product_id FROM product_barcodes WHERE barcode = ?', [query.strip()])}
	rows = [p for p in _products(ctx) if p['id'] in by_barcode or q in _norm(p['name']) or q in _norm(p.get('brand'))]
	# Whole-name matches first, then names starting with it
	rows.sort(key=lambda p: (_norm(p['name']) != q, not _norm(p['name']).startswith(q), _norm(p['name'])))
	units, stock = _units(ctx), (_stock_amounts(ctx) if _can(ctx, 'stock') else None)
	locations = {r['id']: r['name'] for r in ctx.db.query('SELECT id, name FROM locations')}
	out = []
	for p in rows[:limit]:
		item = {'id': p['id'], 'name': p['name'], 'brand': p.get('brand') or None,
			'unit': unit_name(units, p['qu_id_stock']), 'default_location': locations.get(p['location_id'])}
		if stock is not None:
			s = stock.get(p['id'])
			item['in_stock'] = num(s['amount']) if s else 0
		out.append(item)
	return {'products': out, 'more': max(len(rows) - limit, 0)}


@tool('get_stock', 'What is in stock',
	"What the household has in stock: each product's amount, unit, where it is, how much is opened and the "
	'soonest due date. Optionally only one location (Fridge, Pantry...).',
	{'location': {'type': 'string', 'description': "A location's name or id"}})
def get_stock(ctx: Ctx, location=None):
	ctx.require_module('stock', 'view')
	loc = _location(ctx, location) if location not in (None, '') else None
	units = _units(ctx)
	where = {}
	for r in ctx.db.query('SELECT product_id, amount, location_name, location_id FROM stock_current_locations'):
		where.setdefault(r['product_id'], []).append(r)
	out = []
	for r in StockService(ctx).current_stock():
		p = r.get('product') or {}
		places = where.get(r['product_id'], [])
		if loc is not None:
			places = [w for w in places if w['location_id'] == loc['id']]
			if not places:
				continue
		amount = sum(w['amount'] for w in places) if loc is not None else r['amount']
		out.append({'id': r['product_id'], 'name': p.get('name'), 'amount': num(amount),
			'unit': unit_name(units, p.get('qu_id_stock'), amount), 'opened': num(r.get('amount_opened')) or None,
			'due': r.get('best_before_date') if r.get('best_before_date') != '2999-12-31' else None,
			'locations': {w['location_name']: num(w['amount']) for w in places}})
	out.sort(key=lambda x: _norm(x['name']))
	return {'location': loc['name'] if loc else None, 'products': out}


@tool('get_expiring', 'Expiring and running low',
	'What needs attention in stock: products due within some days, ones past their best-before date, '
	'ones expired, and ones below their minimum stock amount.',
	{'days': {'type': 'integer', 'description': 'How far ahead to look; 5 without', 'minimum': 0, 'maximum': 365}})
def get_expiring(ctx: Ctx, days: int = 5):
	ctx.require_module('stock', 'view')
	svc, units = StockService(ctx), _units(ctx)

	def rows(found):
		return [{'id': r['product_id'], 'name': (r.get('product') or {}).get('name'), 'amount': num(r['amount']),
			'unit': unit_name(units, (r.get('product') or {}).get('qu_id_stock'), r['amount']), 'due': r['best_before_date']}
			for r in found]
	missing = [{'id': r['id'], 'name': r['name'], 'missing': num(r['amount_missing']),
		'unit': unit_name(units, (r.get('product') or {}).get('qu_id_stock'), r['amount_missing']),
		'partly_in_stock': bool(r.get('is_partly_in_stock'))} for r in svc.missing_products()]
	return {'due_soon': rows(svc.due_products(days, True, 1)), 'overdue': rows(svc.due_products(-1, False, 1)),
		'expired': rows(svc.due_products(-1, False, 2)), 'below_minimum': missing}


def _stock_change(ctx: Ctx, product: dict, rows, verb: str, amount) -> dict:
	units = _units(ctx)
	return {'product': product['name'], 'product_id': product['id'], verb: _amount(units, amount, product['qu_id_stock']),
		'now_in_stock': _amount(units, _stock_now(ctx, product['id']), product['qu_id_stock']),
		'transaction_id': _transaction_id(rows)}


@tool('use_stock', 'Use or throw out stock',
	"Take an amount of a product out of stock: eaten or used up, or thrown out (spoiled). The amount is in the "
	"product's stock unit (find_products gives it). Gives a transaction_id that undo_stock_change takes back.",
	{'product': {'type': 'string', 'description': "The product's whole name, or its id"},
	 'amount': {'type': 'number', 'description': "How much, in the product's stock unit", 'exclusiveMinimum': 0},
	 'spoiled': {'type': 'boolean', 'description': 'True when it was thrown out rather than used'},
	 'location': {'type': 'string', 'description': 'Only from this location (name or id)'}},
	required=('product', 'amount'), read_only=False)
def use_stock(ctx: Ctx, product, amount, spoiled: bool = False, location=None):
	from ..routers import stock as stock_routes
	p = _product(ctx, product)
	body = {'amount': amount, 'spoiled': bool(spoiled)}
	if location not in (None, ''):
		body['location_id'] = _location(ctx, location, partial=False)['id']
	rows = stock_routes._consume(p['id'], body, ctx)
	return _stock_change(ctx, p, rows, 'thrown_out' if spoiled else 'used', amount)


@tool('add_stock', 'Add to stock',
	"Put an amount of a product into stock, as bought. The amount is in the product's stock unit. Without a "
	"best-before date, the product's default days apply. Gives a transaction_id that undo_stock_change takes back.",
	{'product': {'type': 'string', 'description': "The product's whole name, or its id"},
	 'amount': {'type': 'number', 'description': "How much, in the product's stock unit", 'exclusiveMinimum': 0},
	 'best_before_date': {'type': 'string', 'description': 'YYYY-MM-DD'},
	 'location': {'type': 'string', 'description': "Where it goes (whole name or id); the product's default without"},
	 'price': {'type': 'number', 'description': 'Price per stock unit'}},
	required=('product', 'amount'), read_only=False)
def add_stock(ctx: Ctx, product, amount, best_before_date=None, location=None, price=None):
	from ..routers import stock as stock_routes
	p = _product(ctx, product)
	body = {'amount': amount}
	if best_before_date:
		body['best_before_date'] = _date(best_before_date, 'best_before_date')
	if location not in (None, ''):
		body['location_id'] = _location(ctx, location, partial=False)['id']
	if price is not None:
		body['price'] = price
	rows = stock_routes._add(p['id'], body, ctx)
	return _stock_change(ctx, p, rows, 'added', amount)


@tool('undo_stock_change', 'Undo a stock change',
	'Take back a stock change made by use_stock or add_stock (or any app), by the transaction_id it gave.',
	{'transaction_id': {'type': 'string'}}, required=('transaction_id',), read_only=False)
def undo_stock_change(ctx: Ctx, transaction_id: str):
	from ..routers import stock as stock_routes
	stock_routes.undo_transaction(str(transaction_id), ctx)
	return {'undone': str(transaction_id)}


# ------------------------------------------------------------------------------------------------ shopping list

def _lists(ctx: Ctx) -> list[dict]:
	return ctx.db.query('SELECT id, name FROM shopping_lists ORDER BY id')


@tool('get_shopping_list', 'Shopping list',
	"What's on the shopping lists: each item's id, what it is, how much and whether it's checked off. Only one "
	'list when one is named; every list without.',
	{'list': {'type': 'string', 'description': "A shopping list's name or id"},
	 'include_done': {'type': 'boolean', 'description': 'Also items already checked off; true without'}})
def get_shopping_list(ctx: Ctx, list=None, include_done: bool = True):
	ctx.require_module('shopping_list', 'view')
	lists = _lists(ctx)
	if list not in (None, ''):
		lists = [resolve(lists, list, 'shopping list')]  # reading: part of a name will do
	units = _units(ctx)
	products = {p['id']: p for p in _products(ctx, active_only=False)}
	out = []
	for sl in lists:
		items = []
		for r in ctx.db.query('SELECT * FROM shopping_list WHERE shopping_list_id = ? ORDER BY id', [sl['id']]):
			if r.get('done') and not include_done:
				continue
			p = products.get(r.get('product_id'))
			items.append({'id': r['id'], 'item': p['name'] if p else r.get('note'), 'product_id': r.get('product_id'),
				'amount': _amount(units, r.get('amount') or 1, r.get('qu_id')), 'note': r.get('note') if p else None,
				'done': bool(r.get('done'))})
		out.append({'id': sl['id'], 'name': sl['name'], 'items': items})
	return {'lists': out}


@tool('add_to_shopping_list', 'Add to the shopping list',
	"Put something on a shopping list. When `item` is a product's name (any case) or id, the product goes on "
	"the list, its amount added to any already there; when no product's name has it, it goes on as a note. When "
	"it's only part of some products' names, you're told which; pass one's id, or set as_note to add the words as they are.",
	{'item': {'type': 'string', 'description': "A product's name or id, or words for a note"},
	 'amount': {'type': 'number', 'description': '1 without', 'exclusiveMinimum': 0},
	 'list': {'type': 'string', 'description': "A shopping list's whole name or id; the first list without"},
	 'note': {'type': 'string', 'description': "A note on a product's line, such as a size or brand"},
	 'as_note': {'type': 'boolean', 'description': 'Add `item` as a note even if it matches products'}},
	required=('item',), read_only=False)
def add_to_shopping_list(ctx: Ctx, item: str, amount=1, list=None, note=None, as_note: bool = False):
	from ..routers import objects as object_routes
	from ..routers import stock as stock_routes
	lists = _lists(ctx)
	sl = resolve(lists, list, 'shopping list', partial=False) if list not in (None, '') else (lists[0] if lists else None)
	if sl is None:
		raise ToolError('There is no shopping list')
	product = None
	if not as_note:
		try:
			product = _product(ctx, item)
		except ToolError as e:
			if e.candidates:
				raise ToolError(f'{e} Or set as_note to add "{item}" as a note.', e.candidates)
	if product is not None:
		stock_routes.add_to_list({'product_id': product['id'], 'product_amount': amount, 'list_id': sl['id'],
			**({'note': note} if note else {})}, ctx)
		row = ctx.db.one('SELECT id FROM shopping_list WHERE product_id = ? AND shopping_list_id = ?', [product['id'], sl['id']])
		return {'added': product['name'], 'product_id': product['id'], 'amount': num(amount), 'list': sl['name'],
			'item_id': row['id'] if row else None}
	text = item.strip() + (f' ({note.strip()})' if note else '')
	made = object_routes.add_object('shopping_list', {'note': text, 'amount': amount, 'shopping_list_id': sl['id']}, ctx)
	return {'added': text, 'as_note': True, 'amount': num(amount), 'list': sl['name'], 'item_id': made['created_object_id']}


@tool('check_off_shopping_items', 'Check off shopping items',
	'Mark shopping list items as got (or, with done false, not got yet), by the ids get_shopping_list gives.',
	{'item_ids': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 1},
	 'done': {'type': 'boolean', 'description': 'true without'}},
	required=('item_ids',), read_only=False)
def check_off_shopping_items(ctx: Ctx, item_ids: list, done: bool = True):
	from ..routers import objects as object_routes
	for i in item_ids:
		object_routes.edit_object('shopping_list', str(int(i)), {'done': 1 if done else 0}, ctx)
	return {'done' if done else 'not_done': [int(i) for i in item_ids]}


@tool('remove_from_shopping_list', 'Remove shopping items',
	'Take items off a shopping list altogether, by the ids get_shopping_list gives.',
	{'item_ids': {'type': 'array', 'items': {'type': 'integer'}, 'minItems': 1}},
	required=('item_ids',), read_only=False, destructive=True)
def remove_from_shopping_list(ctx: Ctx, item_ids: list):
	from ..routers import objects as object_routes
	for i in item_ids:
		object_routes.delete_object('shopping_list', str(int(i)), ctx)
	return {'removed': [int(i) for i in item_ids]}


# ------------------------------------------------------------------------------------------------ meal plan

def _sections(ctx: Ctx) -> list[dict]:
	return ctx.db.query('SELECT id, name FROM meal_plan_sections ORDER BY sort_number, id')


@tool('get_meal_plan', 'Meal plan',
	"What's planned to eat, day by day: recipes (with servings), products, notes and school meals, in their "
	'meal sections (Breakfast, Dinner...), and whether each is done. Each entry has an id for set_meal_done.',
	{'start': {'type': 'string', 'description': 'First day, YYYY-MM-DD; today without'},
	 'days': {'type': 'integer', 'description': 'How many days; 7 without', 'minimum': 1, 'maximum': 62}})
def get_meal_plan(ctx: Ctx, start=None, days: int = 7):
	ctx.require_module('meal_plan', 'view')
	first = dt.date.fromisoformat(_date(start, 'start') or today())
	last = first + dt.timedelta(days=days - 1)
	rows = ctx.db.query('SELECT * FROM meal_plan WHERE day BETWEEN ? AND ? ORDER BY day, id', [first.isoformat(), last.isoformat()])
	school_menus.mark(ctx.db, rows, config=ctx.config)
	sections = {s['id']: s['name'] for s in _sections(ctx)}
	recipes = {r['id']: r['name'] for r in ctx.db.query('SELECT id, name FROM recipes')}
	products = {p['id']: p for p in _products(ctx, active_only=False)}
	units = _units(ctx)
	by_day = {}
	for r in rows:
		entry = {'id': r['id'], 'section': sections.get(r.get('section_id')), 'done': bool(r.get('done'))}
		if r['type'] == 'recipe':
			entry.update(recipe=recipes.get(r.get('recipe_id')), recipe_id=r.get('recipe_id'), servings=num(r.get('recipe_servings')))
		elif r['type'] == 'product':
			p = products.get(r.get('product_id')) or {}
			entry.update(product=p.get('name'), product_id=r.get('product_id'),
				amount=_amount(units, r.get('product_amount') or 1, r.get('product_qu_id') or p.get('qu_id_stock')))
		if r.get('note'):
			entry['note'] = r['note']
		if r.get('basil_school'):
			entry['school_meal'] = True
		by_day.setdefault(r['day'], []).append(entry)
	return {'from': first.isoformat(), 'to': last.isoformat(),
		'days': [{'day': d, 'weekday': dt.date.fromisoformat(d).strftime('%A'), 'meals': m} for d, m in by_day.items()]}


@tool('plan_meal', 'Plan a meal',
	'Put a recipe, a product or a note on the meal plan for a day, in a meal section if there are some. Give '
	'exactly one of recipe, product or note (a recipe or product can have a note too).',
	{'day': {'type': 'string', 'description': 'YYYY-MM-DD, or today or tomorrow'},
	 'recipe': {'type': 'string', 'description': "A recipe's whole name, or its id"},
	 'servings': {'type': 'number', 'description': "For a recipe; the recipe's own servings without", 'exclusiveMinimum': 0},
	 'product': {'type': 'string', 'description': "A product's whole name, or its id; a leftover, say"},
	 'amount': {'type': 'number', 'description': "For a product, in its stock unit; 1 without", 'exclusiveMinimum': 0},
	 'note': {'type': 'string', 'description': 'Words for the plan: a meal with no recipe, or a note on one'},
	 'section': {'type': 'string', 'description': "A meal section's whole name, or its id (Breakfast, Dinner...)"}},
	required=('day',), read_only=False)
def plan_meal(ctx: Ctx, day, recipe=None, servings=None, product=None, amount=None, note=None, section=None):
	from ..routers import objects as object_routes
	day = _date(day, 'day')
	if (recipe not in (None, '')) + (product not in (None, '')) > 1:
		raise ToolError('Give a recipe or a product, not both')
	body: dict = {'day': day}
	if recipe not in (None, ''):
		r = resolve(ctx.db.query("SELECT * FROM recipes WHERE type = 'normal' ORDER BY name"), recipe, 'recipe', partial=False)
		body.update(type='recipe', recipe_id=r['id'], recipe_servings=servings or r.get('desired_servings') or r.get('base_servings') or 1)
		what = r['name']
	elif product not in (None, ''):
		p = _product(ctx, product)
		body.update(type='product', product_id=p['id'], product_amount=amount or 1, product_qu_id=p['qu_id_stock'])
		what = p['name']
	elif note not in (None, ''):
		body['type'] = 'note'
		what = note
	else:
		raise ToolError('Give a recipe, a product or a note')
	if note:
		body['note'] = note
	named = [s for s in _sections(ctx) if s.get('name')]
	if section not in (None, ''):
		body['section_id'] = resolve(named, section, 'meal section', partial=False)['id']
	made = object_routes.add_object('meal_plan', body, ctx)
	sections = {s['id']: s['name'] for s in named}
	return {'planned': what, 'day': day, 'section': sections.get(body.get('section_id')), 'entry_id': made['created_object_id']}


@tool('set_meal_done', 'Mark a meal done',
	"Mark a meal plan entry as eaten (or, with done false, not yet), by the id get_meal_plan gives. Marking a "
	"recipe done also settles people's requests for it.",
	{'entry_id': {'type': 'integer'}, 'done': {'type': 'boolean', 'description': 'true without'}},
	required=('entry_id',), read_only=False)
def set_meal_done(ctx: Ctx, entry_id: int, done: bool = True):
	from ..routers import objects as object_routes
	object_routes.edit_object('meal_plan', str(int(entry_id)), {'done': 1 if done else 0}, ctx)
	return {'entry_id': int(entry_id), 'done': bool(done)}


# ------------------------------------------------------------------------------------------------ recipes

def _read_recipes(ctx: Ctx):
	if not _can(ctx, 'recipes'):
		ctx.require_module('meal_plan', 'view')  # the meal plan can open its recipes


@tool('find_recipes', 'Find recipes',
	"Search the household's recipes by name, or list them all. Says whether each can be made from what's in "
	"stock and how many ingredients are missing. can_make limits it to the ones that can.",
	{'query': {'type': 'string', 'description': 'Part of a name; every recipe without'},
	 'can_make': {'type': 'boolean', 'description': "Only recipes whose ingredients are all in stock"},
	 'limit': {'type': 'integer', 'description': 'At most this many; 50 without', 'minimum': 1, 'maximum': 200}})
def find_recipes(ctx: Ctx, query=None, can_make: bool = False, limit: int = 50):
	_read_recipes(ctx)
	rows = ctx.db.query("""SELECT r.id, r.name, r.base_servings, rr.need_fulfilled, rr.missing_products_count
		FROM recipes r LEFT JOIN recipes_resolved rr ON rr.recipe_id = r.id WHERE r.type = 'normal' ORDER BY r.name""")
	q = _norm(query)
	rows = [r for r in rows if (not q or q in _norm(r['name'])) and (not can_make or r.get('need_fulfilled'))]
	out = [{'id': r['id'], 'name': r['name'], 'servings': num(r.get('base_servings')),
		'can_make': bool(r.get('need_fulfilled')), 'missing_ingredients': r.get('missing_products_count') or 0} for r in rows[:limit]]
	return {'recipes': out, 'more': max(len(rows) - limit, 0)}


@tool('get_recipe', 'Read a recipe',
	"A recipe's ingredients (each with whether there's enough in stock, and how much is on the shopping list), "
	'its steps, and its servings.',
	{'recipe': {'type': 'string', 'description': "The recipe's name or id"}}, required=('recipe',))
def get_recipe(ctx: Ctx, recipe):
	_read_recipes(ctx)
	r = resolve(ctx.db.query("SELECT * FROM recipes WHERE type = 'normal' ORDER BY name"), recipe, 'recipe')
	units = _units(ctx)
	products = {p['id']: p for p in _products(ctx, active_only=False)}
	resolved = {x['recipe_pos_id']: x for x in ctx.db.query('SELECT * FROM recipes_pos_resolved WHERE recipe_id = ?', [r['id']])}
	ingredients = []
	for pos in ctx.db.query('SELECT * FROM recipes_pos WHERE recipe_id = ? ORDER BY ingredient_group, id', [r['id']]):
		p = products.get(pos['product_id']) or {}
		x = resolved.get(pos['id']) or {}
		ingredients.append({'product': p.get('name'), 'product_id': pos['product_id'],
			'amount': pos.get('variable_amount') or _amount(units, pos.get('amount'), pos.get('qu_id')),
			'group': pos.get('ingredient_group') or None, 'note': pos.get('note') or None,
			'enough_in_stock': bool(x.get('need_fulfilled')) if x else None,
			'on_shopping_list': num(x.get('amount_on_shopping_list')) or None if x else None})
	fulfilled = ctx.db.one('SELECT need_fulfilled FROM recipes_resolved WHERE recipe_id = ?', [r['id']]) or {}
	return {'id': r['id'], 'name': r['name'], 'servings': num(r.get('base_servings')),
		'can_make': bool(fulfilled.get('need_fulfilled')), 'ingredients': ingredients,
		'steps': recipe_steps.read(ctx.db, r['id'])['steps']}


@tool('add_missing_ingredients_to_shopping_list', 'Shop for a recipe',
	"Put a recipe's ingredients that aren't in stock (and aren't already on the list) on the shopping list.",
	{'recipe': {'type': 'string', 'description': "The recipe's whole name, or its id"}}, required=('recipe',), read_only=False)
def add_missing_ingredients(ctx: Ctx, recipe):
	from ..routers import recipes as recipe_routes
	_read_recipes(ctx)
	r = resolve(ctx.db.query("SELECT * FROM recipes WHERE type = 'normal' ORDER BY name"), recipe, 'recipe', partial=False)
	before = {x['id']: x['amount'] for x in ctx.db.query('SELECT id, amount FROM shopping_list')}
	recipe_routes.add_not_fulfilled(r['id'], {}, ctx)
	units = _units(ctx)
	products = {p['id']: p['name'] for p in _products(ctx, active_only=False)}
	added = [f"{_amount(units, (x['amount'] or 0) - (before.get(x['id']) or 0), x['qu_id'])} {products.get(x['product_id'])}"
		for x in ctx.db.query('SELECT * FROM shopping_list') if (x['amount'] or 0) != (before.get(x['id']) or 0)]
	return {'recipe': r['name'], 'added': added}


# ------------------------------------------------------------------------------------------------ chores

@tool('get_chores', 'Chores',
	"The household's chores: when each is next due, who it's assigned to, and when it was last done. Overdue "
	'ones first.',
	{'assigned_to_me': {'type': 'boolean', 'description': 'Only the chores assigned to whoever this key belongs to'}})
def get_chores(ctx: Ctx, assigned_to_me: bool = False):
	ctx.require_module('chores', 'view')
	users = _users(ctx)
	now = dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
	rows = ctx.db.query("""SELECT cc.*, c.description FROM chores_current cc JOIN chores c ON c.id = cc.chore_id
		WHERE IFNULL(c.active, 1) = 1""")
	if assigned_to_me:
		rows = [r for r in rows if r.get('next_execution_assigned_to_user_id') == ctx.user_id]
	rows.sort(key=lambda r: (r.get('next_estimated_execution_time') is None, r.get('next_estimated_execution_time') or ''))
	return {'me': users.get(ctx.user_id), 'chores': [{
		'id': r['chore_id'], 'name': r['chore_name'], 'next_due': r.get('next_estimated_execution_time'),
		'overdue': bool(r.get('next_estimated_execution_time') and r['next_estimated_execution_time'] < now and not r.get('is_paused')),
		'assigned_to': users.get(r.get('next_execution_assigned_to_user_id')), 'last_done': r.get('last_tracked_time'),
		'paused': bool(r.get('is_paused')), 'description': r.get('description') or None} for r in rows]}


@tool('complete_chore', 'Check off a chore',
	'Mark a chore done now, as whoever this key belongs to (or skip this turn of it). Its next due date and '
	'assignee move on.',
	{'chore': {'type': 'string', 'description': "The chore's whole name, or its id"},
	 'skipped': {'type': 'boolean', 'description': 'Skip this turn rather than do it'}},
	required=('chore',), read_only=False)
def complete_chore(ctx: Ctx, chore, skipped: bool = False):
	from ..routers import chores as chore_routes
	c = resolve(ctx.db.query('SELECT id, name FROM chores WHERE IFNULL(active, 1) = 1 ORDER BY name'), chore, 'chore', partial=False)
	log = chore_routes.track_execution(c['id'], {'skipped': bool(skipped)}, ctx)
	nxt = ctx.db.one('SELECT next_estimated_execution_time, next_execution_assigned_to_user_id FROM chores_current WHERE chore_id = ?', [c['id']]) or {}
	return {'chore': c['name'], 'skipped': bool(skipped), 'execution_id': log.get('id') if log else None,
		'next_due': nxt.get('next_estimated_execution_time'), 'next_assigned_to': _users(ctx).get(nxt.get('next_execution_assigned_to_user_id'))}


# ------------------------------------------------------------------------------------------------ activity

@tool('get_recent_activity', 'Recent activity',
	"What's happened across the household lately, newest first: stock added and used, shopping, meals planned, "
	'recipes cooked, chores done, each with who and how they were connected. Needs Manage on a module; it '
	'shows the modules this key manages.',
	{'limit': {'type': 'integer', 'description': '30 without', 'minimum': 1, 'maximum': 200}})
def get_recent_activity(ctx: Ctx, limit: int = 30):
	page = activity.feed(ctx, None, None, int(limit))
	keep = {'at': 'at', 'source': 'source', 'text': 'text', 'detail': 'detail', 'user_name': 'who', 'via': 'via', 'undone': 'undone'}
	return {'items': [{out: e.get(k) for k, out in keep.items() if e.get(k) not in (None, False)} for e in page['items']]}


# ------------------------------------------------------------------------------------------------ calling them

def _kind_ok(schema: dict, value) -> bool:
	"""Whether an argument is of its schema's type. A name may come as a number (an id), a number as text."""
	kind = schema.get('type')
	if value is None or isinstance(value, bool):
		return value is None or kind == 'boolean'
	if kind == 'string':
		return isinstance(value, (str, int))
	if kind in ('number', 'integer'):
		if isinstance(value, str):
			try:
				value = float(value)
			except ValueError:
				return False
		return isinstance(value, (int, float)) and (kind == 'number' or float(value).is_integer())
	if kind == 'array':
		return isinstance(value, list) and all(_kind_ok(schema.get('items', {}), v) for v in value)
	return kind != 'boolean'


def call(ctx: Ctx, name: str, arguments: dict) -> dict:
	"""Runs a tool. Raises KeyError for one there isn't, ToolError or GrocyError for a refusal."""
	t = TOOLS[name]
	unknown = set(arguments) - set(t.params)
	if unknown:
		raise ToolError(f"{name} doesn't take {', '.join(sorted(unknown))}")
	wrong = [k for k, v in arguments.items() if not _kind_ok(t.params[k], v)]
	if wrong:
		raise ToolError('; '.join(f"{k} must be {t.params[k]['type'].replace('array', 'a list').replace('integer', 'a whole number')}"
			for k in wrong))
	for k, v in list(arguments.items()):
		kind = t.params[k].get('type')
		if isinstance(v, str) and kind in ('number', 'integer'):
			arguments[k] = int(float(v)) if kind == 'integer' else float(v)
		elif kind == 'integer' and isinstance(v, float):
			arguments[k] = int(v)
	missing = [p for p in t.required if arguments.get(p) in (None, '')]
	if missing:
		raise ToolError(f"{name} needs {', '.join(missing)}")
	return t.run(ctx, **arguments)
