"""A recipe's instructions as ordered steps (migration 9023), for the apps' cooking mode, and a recipe made
from a meal idea (Gemini's, in the apps) with its ingredients matched to the household's products.

grocy keeps a recipe's instructions in recipes.description, as HTML. The steps are kept in basil_recipe_steps
and written into the description too, as a numbered list, so grocy and its other clients still show them.
A description that no longer matches the saved steps was edited elsewhere (grocy's own page, an older Basil):
then it wins, and the steps are read from it, one per paragraph, line or list item. A recipe with no saved
steps yet is read the same way.
"""

from __future__ import annotations

import html
import re

from ..errors import GrocyError
from . import product_review, recipe_text_ingredients

MAX_STEPS = 100
MAX_STEP = 4000

# ------------------------------------------------------------------ description <-> steps


def render(steps: list[str]) -> str:
	"""The description for these steps: grocy's HTML, a numbered list; '' for none."""
	if not steps:
		return ''
	items = ''.join('<li>' + html.escape(s, quote=False).replace('\n', '<br>') + '</li>' for s in steps)
	return f'<ol>{items}</ol>'


# A step's own number or bullet, which the list numbers anyway: "1.", "2)", "Step 3:", "•", "-"
LEAD = re.compile(r'^\s*(?:(?:step\s*)?\d{1,3}\s*[.):\-]\s+|step\s*\d{1,3}\s*$|[•\-*–]\s+)', re.IGNORECASE)


def split(description: str | None) -> list[str]:
	"""The steps in a description, HTML or plain text: one per list item, paragraph or line."""
	text = str(description or '')
	if '<' in text:
		text = re.sub(r'<br\s*/?>\s*</(p|li|div)>', r'</\1>', text, flags=re.IGNORECASE)
		text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
		text = re.sub(r'</(p|div|li|h[1-6]|tr)\s*>', '\n', text, flags=re.IGNORECASE)
		text = re.sub(r'<[^>]*>', '', text)
		text = html.unescape(text).replace('\xa0', ' ')
	steps = []
	for line in text.replace('\r', '').split('\n'):
		line = LEAD.sub('', line.strip()).strip()
		if line:
			steps.append(line)
	return steps


def clean(steps) -> list[str]:
	"""Steps as a client sent them: a list of strings, blank ones dropped."""
	if not isinstance(steps, list) or any(not isinstance(s, str) for s in steps):
		raise GrocyError('Give steps: a list of strings')
	out = [s.replace('\r', '').strip() for s in steps]
	out = [s for s in out if s]
	if len(out) > MAX_STEPS:
		raise GrocyError(f'A recipe can have at most {MAX_STEPS} steps')
	if any(len(s) > MAX_STEP for s in out):
		raise GrocyError(f'A step can be at most {MAX_STEP} characters')
	return out


def _recipe(db, recipe_id) -> dict:
	recipe = db.get('recipes', recipe_id)
	if recipe is None:
		raise GrocyError('Recipe does not exist', 404)
	return recipe


def read(db, recipe_id) -> dict:
	"""{"steps": [...], "saved": whether they're Basil's saved steps rather than read from the description}."""
	recipe = _recipe(db, recipe_id)
	saved = [r['text'] for r in db.query('SELECT text FROM basil_recipe_steps WHERE recipe_id = ? ORDER BY position, id', [recipe_id])]
	description = recipe.get('description') or ''
	if saved and render(saved) == description:
		return {'steps': saved, 'saved': True}
	return {'steps': split(description), 'saved': False}


def write(db, recipe_id, steps: list[str]) -> dict:
	"""Saves the steps, and the description to match."""
	_recipe(db, recipe_id)
	db.execute('DELETE FROM basil_recipe_steps WHERE recipe_id = ?', [recipe_id])
	for n, text in enumerate(steps, 1):
		db.insert('basil_recipe_steps', {'recipe_id': recipe_id, 'position': n, 'text': text})
	db.update('recipes', recipe_id, {'description': render(steps)})
	return {'steps': steps, 'saved': bool(steps)}


def copy(db, from_id, to_id):
	db.execute('''INSERT INTO basil_recipe_steps (recipe_id, position, text)
		SELECT ?, position, text FROM basil_recipe_steps WHERE recipe_id = ? ORDER BY position, id''', [to_id, from_id])


# ------------------------------------------------------------------ a recipe from a meal idea

# Everyday ways of writing a unit, for finding it among the household's quantity units
UNIT_WORDS = {
	'g': ('g', 'gram', 'grams', 'gramme', 'grammes', 'gr'),
	'kg': ('kg', 'kilogram', 'kilograms', 'kilo', 'kilos'),
	'mg': ('mg', 'milligram', 'milligrams'),
	'ml': ('ml', 'millilitre', 'millilitres', 'milliliter', 'milliliters'),
	'l': ('l', 'litre', 'litres', 'liter', 'liters'),
	'tbsp': ('tbsp', 'tbs', 'tablespoon', 'tablespoons', 'tbl'),
	'tsp': ('tsp', 'teaspoon', 'teaspoons'),
	'cup': ('cup', 'cups', 'c'),
	'oz': ('oz', 'ounce', 'ounces'),
	'lb': ('lb', 'lbs', 'pound', 'pounds'),
	'piece': ('piece', 'pieces', 'pc', 'pcs', 'whole', 'item', 'items', 'each'),
}
ALIAS = {w: key for key, words in UNIT_WORDS.items() for w in words}
# Never an ingredient to stock or buy
NEVER = {'water', 'tap water', 'cold water', 'hot water', 'warm water', 'boiling water', 'ice', 'ice cubes'}


def _norm(s) -> str:
	return re.sub(r'\s+', ' ', str(s or '').strip().lower())


def _unit_key(s) -> str:
	s = _norm(s).rstrip('.')
	return ALIAS.get(s, s)


def _forms(name: str) -> set[str]:
	"""A name and its plain singular and plural: tomatoes, tomato; berries, berry."""
	n = _norm(name)
	out = {n}
	if n.endswith('ies') and len(n) > 4:
		out.add(n[:-3] + 'y')
	elif n.endswith('es') and len(n) > 3:
		out |= {n[:-2], n[:-1]}
	elif n.endswith('s') and len(n) > 2:
		out.add(n[:-1])
	if n.endswith('y') and len(n) > 2:
		out.add(n[:-1] + 'ies')
	out |= {n + 's', n + 'es'}
	return out


def _generic_ids(products: list[dict]) -> set:
	"""The generic products (grocy's parents): ones an active product has as its parent, or that keep no stock of
	their own."""
	out = {p['parent_product_id'] for p in products if p.get('parent_product_id') and p.get('active') != 0}
	return out | {p['id'] for p in products if str(p.get('no_own_stock') or 0) == '1'}


def find_product(products: list[dict], name: str, stock_item: str = '') -> dict | None:
	"""The household's product for an ingredient: the stock item the model named, else one with the
	ingredient's name (singular or plural), else the one product whose name ends with it ("spinach" in
	"Baby spinach"), an active one first and a generic one before a brand. A brand is linked through its generic
	product ("Large Brown Eggs" is Eggs), so every brand's stock counts for the recipe."""
	generic = _generic_ids(products)
	by_id = {p['id']: p for p in products}

	def pick(hits):
		hits = sorted(hits, key=lambda p: (p.get('active') == 0, p['id'] not in generic, p['id']))
		return hits[0] if hits else None

	def up(p):
		parent = by_id.get(p.get('parent_product_id')) if p else None
		return parent if parent and parent.get('active') != 0 else p

	by_name: dict[str, list[dict]] = {}
	for p in products:
		by_name.setdefault(_norm(p['name']), []).append(p)
	for want in (stock_item, name):
		if want and _norm(want) in by_name:
			return up(pick(by_name[_norm(want)]))
	for want in (stock_item, name):
		if not want:
			continue
		for form in _forms(want):
			if form in by_name:
				return up(pick(by_name[form]))
	forms = _forms(name) if name else set()
	ends = [p for p in products if p.get('active') != 0 and any(_norm(p['name']).endswith(' ' + f) for f in forms)]
	if len(ends) > 1:
		# Brands of one generic product ("Kirkland eggs", "Organic eggs") are that product
		parents = {up(p)['id'] for p in ends}
		ends = [by_id[parents.pop()]] if len(parents) == 1 else ends
	return up(ends[0]) if len(ends) == 1 else None


def find_unit(units: list[dict], unit: str) -> dict | None:
	key = _unit_key(unit)
	if not key:
		return None
	for u in units:
		if _unit_key(u['name']) == key or (u.get('name_plural') and _unit_key(u['name_plural']) == key):
			return u
	return None


# Units that measure rather than count: a count ("2 onions") never goes in one of these
MEASURES = {'g', 'kg', 'mg', 'ml', 'l', 'tbsp', 'tsp', 'cup', 'oz', 'lb'}


def is_measure(unit: dict | None) -> bool:
	return bool(unit) and _unit_key(unit['name']) in MEASURES


def piece_like(unit: dict | None, names=()) -> bool:
	"""A unit for one of something: Piece, Item, Each, or one named for the thing itself (Egg for Eggs, Nugget
	for Chicken nuggets)."""
	if not unit:
		return False
	own = {_norm(unit['name']), _norm(unit.get('name_plural') or '')} - {''}
	if any(ALIAS.get(n.rstrip('.')) == 'piece' for n in own):
		return True
	forms = set()
	for n in names:
		if n:
			forms |= _forms(n) | _forms(_norm(n).split(' ')[-1])
	return bool(own & forms)


def count_unit(product: dict, units_by_id: dict, conversions: list[dict], ingredient: str = '') -> tuple[int, float] | None:
	"""The unit a count of this product is in ("6 eggs", "12 nuggets"), and how many of it make one of the
	product's stock unit: the stock unit itself, or a unit it converts to, that is for one piece (Piece, Egg);
	else its consume unit, when that's smaller than the stock unit (a Slice of a Loaf) and isn't a measure.
	None when it has neither: a count of Packs or Bags can't be told apart from a count of what's in them.
	[conversions] are rows of cache__quantity_unit_conversions_resolved, any product's."""
	stock = product['qu_id_stock']
	options = [(stock, 1.0)]
	for c in conversions:
		if c['product_id'] == product['id'] and c['from_qu_id'] == stock and c['to_qu_id'] != stock and c['factor'] and float(c['factor']) > 0:
			options.append((c['to_qu_id'], float(c['factor'])))
	names = (product.get('name') or '', ingredient)
	for qu, factor in options:
		if piece_like(units_by_id.get(qu), names):
			return qu, factor
	consume = product.get('qu_id_consume')
	for qu, factor in options:
		if qu == consume and qu != stock and factor > 1 and not is_measure(units_by_id.get(qu)):
			return qu, factor
	return None


def _number(value) -> float | None:
	"""6, "6", "1.5", "1/2", "1 1/2", "½"; None for "a pinch"."""
	if isinstance(value, bool):
		return None
	if isinstance(value, (int, float)):
		return float(value) if value > 0 else None
	s = _norm(value).replace(',', '.')
	s = s.replace('½', ' 1/2').replace('¼', ' 1/4').replace('¾', ' 3/4').replace('⅓', ' 1/3').replace('⅔', ' 2/3').strip()
	m = re.fullmatch(r'(\d+(?:\.\d+)?)?\s*(?:(\d+)\s*/\s*(\d+))?', s)
	if not s or not m or not (m[1] or m[2]):
		return None
	n = float(m[1] or 0)
	if m[2] and int(m[3]):
		n += int(m[2]) / int(m[3])
	return n if n > 0 else None


def _amount_text(amount, unit) -> str:
	a = amount if isinstance(amount, str) else ('' if amount is None else ('%g' % amount))
	return ' '.join(x for x in (str(a).strip(), str(unit or '').strip()) if x)


def _ingredients(body) -> list[dict]:
	items = body.get('ingredients', [])
	if not isinstance(items, list) or any(not isinstance(g, dict) for g in items):
		raise GrocyError('Give ingredients: a list of {"name", "amount", "unit", "stock_item", "from", "note"}')
	out = []
	for g in items:
		name = str(g.get('name') or '').strip()
		if not name:
			continue
		out.append({'name': name[:120], 'amount': g.get('amount'), 'unit': str(g.get('unit') or '').strip()[:40],
			'stock_item': str(g.get('stock_item') or '').strip(), 'from': g.get('from') if g.get('from') in ('stock', 'staple', 'buy') else 'stock',
			'note': str(g.get('note') or '').strip()[:200]})
	return out


def _new_product(ctx, name: str, unit: dict | None, count: bool = False) -> int:
	db = ctx.db
	settings = ctx.users.get_settings()

	def preset(key, table):
		v = settings.get(key)
		if v not in (None, '', '-1', -1) and db.get(table, v):
			return int(v)
		return None

	location = preset('product_presets_location_id', 'locations') or db.scalar('SELECT id FROM locations WHERE active = 1 ORDER BY id LIMIT 1')
	if location is None:
		raise GrocyError('Add a location first')
	piece = db.scalar("SELECT id FROM quantity_units WHERE active = 1 AND lower(name) IN ('piece', 'item') ORDER BY id LIMIT 1")
	# A count ("3 limes") makes it in pieces, so the count stays a count
	qu = (unit or {}).get('id') or (count and piece) or preset('product_presets_qu_id', 'quantity_units') or piece \
		or db.scalar('SELECT id FROM quantity_units WHERE active = 1 ORDER BY id LIMIT 1')
	if qu is None:
		raise GrocyError('Add a quantity unit first')
	product_id = db.insert('products', {'name': name[:1].upper() + name[1:], 'location_id': location, 'qu_id_purchase': qu,
		'qu_id_stock': qu, 'qu_id_consume': qu, 'qu_id_price': qu})
	product_review.record(ctx, product_id)
	return product_id


def create_recipe(ctx, body: dict) -> dict:
	"""A new recipe from a meal idea: its name, servings, steps and ingredients. Each ingredient goes in
	as an ingredient row on the household's product of that name, in its unit where the product converts
	to it. A count with no unit ("6 eggs") goes in the product's unit for one piece (count_unit): never as
	6 of its stock unit when that's a Pack or a Bag, which servings would then multiply. In another unit, or
	a count of a product with no unit for one piece, the row only checks that some is in stock (one of the
	product's own unit, should it go on the shopping list, whatever the servings) and shows the amount as
	written.
	An ingredient no product matches becomes a new product (in the user's default location and unit),
	so it shows as missing and can go on the shopping list; a pantry staple ("from": "staple") or water
	that matches none is left out, as the household always has it. A user who may not add products gets
	those left out too. With "create_products": false (a recipe imported from a photo or file), no product is
	made: an ingredient no product matches is kept as a text-only ingredient (recipe_text_ingredients).
	A count no unit converts ("6 tortillas" of a product kept in packs) reads as written, "6 tortillas", and
	checks only that one pack is in stock. -> {"created_object_id", "ingredients": [{"name", "product_id",
	"product_name", "created", "skipped", "text"}]}"""
	db = ctx.db
	name = str(body.get('name') or '').strip()
	if not name:
		raise GrocyError('Give the recipe a name')
	servings = body.get('servings', 1)
	if isinstance(servings, bool) or not isinstance(servings, (int, float)) or not 0 < servings <= 1000:
		raise GrocyError('servings must be a number above 0')
	steps = clean(body.get('steps', []))
	ingredients = _ingredients(body)
	may_add_products = ctx.users.module_level('stock') in ('edit', 'manage')
	create_products = body.get('create_products', True)
	if not isinstance(create_products, bool):
		raise GrocyError('create_products must be true or false')

	products = db.query('SELECT id, name, active, qu_id_stock, qu_id_consume, parent_product_id, no_own_stock FROM products')
	units = db.query('SELECT id, name, name_plural FROM quantity_units WHERE active = 1')
	units_by_id = {u['id']: u for u in units}
	recipe_id = db.insert('recipes', {'name': name[:200], 'base_servings': servings, 'desired_servings': servings, 'type': 'normal'})
	db.update('recipes', recipe_id, {'desired_servings': servings})  # grocy's trigger copies base_servings, as an int
	write(db, recipe_id, steps)

	out = []
	text_only = []
	for g in ingredients:
		product = find_product(products, g['name'], g['stock_item'])
		unit = find_unit(units, g['unit'])
		created = False
		if product is None:
			if g['from'] == 'staple' or _norm(g['name']) in NEVER or (create_products and not may_add_products):
				out.append({'name': g['name'], 'product_id': None, 'product_name': None, 'created': False, 'skipped': True, 'text': False})
				continue
			if not create_products:
				text_only.append({'name': g['name'][:recipe_text_ingredients.MAX_NAME],
					'amount_text': _amount_text(g['amount'], g['unit'])[:recipe_text_ingredients.MAX_AMOUNT] or None,
					'note': g['note'] or None})
				out.append({'name': g['name'], 'product_id': None, 'product_name': None, 'created': False, 'skipped': False, 'text': True})
				continue
			product_id = _new_product(ctx, g['name'], unit, count=not g['unit'])
			product = db.one('SELECT id, name, active, qu_id_stock, qu_id_consume, parent_product_id, no_own_stock FROM products WHERE id = ?', [product_id])
			products.append(product)
			created = True

		amount = _number(g['amount'])
		row = {'recipe_id': recipe_id, 'product_id': product['id'], 'note': g['note'] or None}
		factor = qu_id = None
		if amount is not None:
			if unit:
				qu_id = unit['id']
				if qu_id == product['qu_id_stock']:
					factor = 1.0
				else:
					conv = db.one('SELECT factor FROM cache__quantity_unit_conversions_resolved WHERE product_id = ? AND from_qu_id = ? AND to_qu_id = ?',
						[product['id'], product['qu_id_stock'], qu_id])
					factor = float(conv['factor']) if conv and conv['factor'] else None
			elif not g['unit']:
				conversions = db.query('SELECT product_id, from_qu_id, to_qu_id, factor FROM cache__quantity_unit_conversions_resolved WHERE product_id = ?',
					[product['id']])
				qu_id, factor = count_unit(product, units_by_id, conversions, g['name']) or (None, None)
		if factor:
			row.update({'amount': amount / factor, 'qu_id': qu_id})
		else:
			# A unit this product doesn't convert to ("2 cloves", "a pinch"): only check some is in stock, one
			# of its own unit (what goes on the shopping list when there's none), and show the amount as the
			# recipe gives it
			# A count with no unit reads with the ingredient's own word, "6 tortillas", rather than a bare 6
			label = _amount_text(g['amount'], g['unit'] or (g['name'] if amount is not None else ''))
			row.update({'amount': 1, 'qu_id': product['qu_id_stock'], 'only_check_single_unit_in_stock': 1,
				'variable_amount': label[:recipe_text_ingredients.MAX_AMOUNT] or None})
		db.insert('recipes_pos', row)
		out.append({'name': g['name'], 'product_id': product['id'], 'product_name': product['name'], 'created': created, 'skipped': False, 'text': False})
	if text_only:
		recipe_text_ingredients.write(db, recipe_id, text_only)
	return {'created_object_id': recipe_id, 'ingredients': out}
