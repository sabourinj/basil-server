"""Recipe amounts servings can't run away with (migration 9031): a count goes in a unit for one piece, an
ingredient that only checks some is in stock is missing one of its unit whatever the servings, the shopping
list gets whole packs, and amounts that look like the wrong unit are asked about (services/recipe_amounts.py)."""

import pytest


@pytest.fixture
def units(api):
	out = {u['name']: u['id'] for u in api.get('/objects/quantity_units')}
	for name, plural in (('Pack', 'Packs'), ('Bag', 'Bags'), ('Loaf', 'Loaves'), ('Slice', 'Slices'), ('Gram', 'Grams'), ('Nugget', 'Nuggets')):
		if name not in out:
			out[name] = api.post('/objects/quantity_units', {'name': name, 'name_plural': plural})['created_object_id']
	return out


@pytest.fixture
def loc(api):
	return api.get('/objects/locations')[0]['id']


def product(api, name, qu, loc, consume=None):
	return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': consume or qu, 'qu_id_price': qu})['created_object_id']


def convert(api, product_id, from_qu, to_qu, factor):
	"""A product's conversion; a product whose units differ already has one (factor 1), which is changed."""
	for c in api.get('/objects/quantity_unit_conversions'):
		if c['product_id'] == product_id and c['from_qu_id'] == from_qu and c['to_qu_id'] == to_qu:
			api.put(f"/objects/quantity_unit_conversions/{c['id']}", {'factor': factor}, expect=204)
			return
	api.post('/objects/quantity_unit_conversions', {'from_qu_id': from_qu, 'to_qu_id': to_qu, 'factor': factor, 'product_id': product_id})


def resolved(api, recipe_id):
	return {p['product_id']: p for p in api.get(f'/objects/recipes_pos_resolved?query[]=recipe_id={recipe_id}')}


def listed(api, product_id):
	return sum(float(i['amount']) for i in api.get('/objects/shopping_list') if i['product_id'] == product_id)


def test_a_count_goes_in_a_unit_for_one_piece(api, units, loc):
	eggs = product(api, 'Eggs', units['Pack'], loc)
	convert(api, eggs, units['Pack'], units['Piece'], 12)
	bread = product(api, 'Sandwich bread', units['Loaf'], loc, consume=units['Slice'])
	convert(api, bread, units['Loaf'], units['Slice'], 20)
	nuggets = product(api, 'Chicken nuggets', units['Bag'], loc)
	convert(api, nuggets, units['Bag'], units['Nugget'], 40)
	limes = product(api, 'Limes', units['Piece'], loc)
	out = api.post('/basil/recipes', {'name': 'Lunch', 'servings': 1, 'ingredients': [
		{'name': 'eggs', 'amount': 2, 'unit': '', 'stock_item': 'Eggs'},
		{'name': 'slices of bread', 'amount': 2, 'unit': '', 'stock_item': 'Sandwich bread'},
		{'name': 'chicken nuggets', 'amount': 6, 'unit': '', 'stock_item': 'Chicken nuggets'},
		{'name': 'limes', 'amount': 2, 'unit': ''},
	]})
	rid = out['created_object_id']
	api.put(f'/objects/recipes/{rid}', {'desired_servings': 4})
	r = resolved(api, rid)
	# 8 eggs, 8 slices and 24 nuggets for 4, not 8 packs, 8 loaves and 24 bags
	assert r[eggs]['qu_id'] == units['Piece'] and r[eggs]['recipe_amount'] == pytest.approx(8 / 12)
	assert r[bread]['qu_id'] == units['Slice'] and r[bread]['recipe_amount'] == pytest.approx(8 / 20)
	assert r[nuggets]['qu_id'] == units['Nugget'] and r[nuggets]['recipe_amount'] == pytest.approx(24 / 40)
	assert r[limes]['qu_id'] == units['Piece'] and r[limes]['recipe_amount'] == pytest.approx(8)
	assert not any(p['only_check_single_unit_in_stock'] for p in r.values())

	# Bought whole: a pack of eggs, a loaf, a bag
	api.post(f'/recipes/{rid}/add-not-fulfilled-products-to-shoppinglist', {}, expect=204)
	assert listed(api, eggs) == 1 and listed(api, bread) == 1 and listed(api, nuggets) == 1 and listed(api, limes) == 8
	assert api.get('/basil/recipes/amount-checks')['checks'] == []


def test_a_count_of_packs_only_checks_some_is_in_stock(api, units, loc):
	nuggets = product(api, 'Chicken nuggets', units['Bag'], loc)
	onions = product(api, 'Onions', units['Gram'], loc)
	out = api.post('/basil/recipes', {'name': 'Dinner', 'servings': 1, 'ingredients': [
		{'name': 'chicken nuggets', 'amount': 6, 'unit': '', 'stock_item': 'Chicken nuggets'},
		{'name': 'onions', 'amount': 2, 'unit': ''},
		{'name': 'limes', 'amount': 3, 'unit': '', 'from': 'buy'},
	]})
	rid = out['created_object_id']
	pos = {p['product_id']: p for p in api.get(f'/objects/recipes_pos?query[]=recipe_id={rid}')}
	for pid in (nuggets, onions):
		assert pos[pid]['only_check_single_unit_in_stock'] == 1 and float(pos[pid]['amount']) == 1
	# A count reads with its ingredient's word (9045)
	assert pos[nuggets]['variable_amount'] == '6 chicken nuggets' and pos[onions]['variable_amount'] == '2 onions'
	# A new product from a count is made in pieces, so the count stays a count
	limes = api.get(f"/objects/products/{out['ingredients'][2]['product_id']}")
	assert limes['qu_id_stock'] == units['Piece'] and not pos[limes['id']]['only_check_single_unit_in_stock']

	# Cooked for 4, still one bag missing, and one on the list
	api.put(f'/objects/recipes/{rid}', {'desired_servings': 4})
	assert float(resolved(api, rid)[nuggets]['missing_amount']) == 1
	api.post(f'/recipes/{rid}/add-not-fulfilled-products-to-shoppinglist', {}, expect=204)
	assert listed(api, nuggets) == 1 and listed(api, onions) == 1
	# Already on the list: not added again
	api.post(f'/recipes/{rid}/add-not-fulfilled-products-to-shoppinglist', {}, expect=204)
	assert listed(api, nuggets) == 1


def test_the_list_gets_whole_purchase_units(api, units, loc):
	flour = api.post('/objects/products', {'name': 'Flour', 'location_id': loc, 'qu_id_purchase': units['Bag'], 'qu_id_stock': units['Gram'],
		'qu_id_consume': units['Gram'], 'qu_id_price': units['Gram']})['created_object_id']
	convert(api, flour, units['Gram'], units['Bag'], 0.001)
	rid = api.post('/objects/recipes', {'name': 'Bread', 'base_servings': 1, 'desired_servings': 1, 'type': 'normal'})['created_object_id']
	api.post('/objects/recipes_pos', {'recipe_id': rid, 'product_id': flour, 'amount': 250, 'qu_id': units['Gram']})
	api.post(f'/recipes/{rid}/add-not-fulfilled-products-to-shoppinglist', {}, expect=204)
	assert listed(api, flour) == 1000


def test_amounts_that_look_like_the_wrong_unit_are_asked_about(api, units, loc):
	eggs = product(api, 'Eggs', units['Pack'], loc)
	convert(api, eggs, units['Pack'], units['Piece'], 12)
	nuggets = product(api, 'Chicken nuggets', units['Bag'], loc)
	bread = product(api, 'Bread', units['Loaf'], loc)
	flour = product(api, 'Flour', units['Gram'], loc)
	limes = product(api, 'Limes', units['Piece'], loc)
	rid = api.post('/objects/recipes', {'name': 'Old recipe', 'base_servings': 1, 'desired_servings': 1, 'type': 'normal'})['created_object_id']
	other = api.post('/objects/recipes', {'name': 'Other', 'base_servings': 1, 'desired_servings': 1, 'type': 'normal'})['created_object_id']
	pos = {}
	for pid, amount, rec in ((eggs, 2, rid), (nuggets, 6, rid), (bread, 1, rid), (flour, 200, rid), (limes, 3, rid), (eggs, 0.5, other), (nuggets, 3, other)):
		qu = api.get(f'/objects/products/{pid}')['qu_id_stock']
		pos[(pid, rec)] = api.post('/objects/recipes_pos', {'recipe_id': rec, 'product_id': pid, 'amount': amount, 'qu_id': qu})['created_object_id']

	checks = api.get(f'/basil/recipes/amount-checks?recipe_id={rid}')['checks']
	by = {c['product_id']: c for c in checks}
	# 1 loaf, grams and pieces are fine
	assert set(by) == {eggs, nuggets}
	assert by[eggs]['kind'] == 'piece' and by[eggs]['amount'] == 2 and by[eggs]['qu_id'] == units['Pack']
	assert by[eggs]['fix_qu_id'] == units['Piece'] and by[eggs]['fix_amount'] == pytest.approx(2 / 12)
	assert by[nuggets]['kind'] == 'bulk' and by[nuggets]['amount'] == 6 and by[nuggets]['fix_qu_id'] is None
	# Every recipe's: half a pack is a measure someone chose; 3 bags is asked about
	every = api.get('/basil/recipes/amount-checks')['checks']
	assert {(c['recipe_id'], c['product_id']) for c in every} == {(rid, eggs), (rid, nuggets), (other, nuggets)}

	left = api.post(f'/basil/recipes/amount-checks/{pos[(eggs, rid)]}', {'action': 'fix'})['checks']
	assert [c['product_id'] for c in left] == [nuggets]
	row = api.get(f'/objects/recipes_pos/{pos[(eggs, rid)]}')
	assert row['qu_id'] == units['Piece'] and float(row['amount']) == pytest.approx(2 / 12)

	assert api.post(f'/basil/recipes/amount-checks/{pos[(nuggets, rid)]}', {'action': 'fix'})['checks'] == []
	row = api.get(f'/objects/recipes_pos/{pos[(nuggets, rid)]}')
	assert row['only_check_single_unit_in_stock'] == 1 and float(row['amount']) == 1 and row['variable_amount'] == '6'

	assert api.post(f'/basil/recipes/amount-checks/{pos[(nuggets, other)]}', {'action': 'keep'})['checks'] == []
	row = api.get(f'/objects/recipes_pos/{pos[(nuggets, other)]}')
	assert row['amount_checked'] == 1 and float(row['amount']) == 3
	assert api.get('/basil/recipes/amount-checks')['checks'] == []

	api.post(f'/basil/recipes/amount-checks/{pos[(nuggets, other)]}', {'action': 'fix'}, expect=400)
	api.post(f'/basil/recipes/amount-checks/{pos[(nuggets, other)]}', {'action': 'nope'}, expect=400)
	api.post('/basil/recipes/amount-checks/999999', {'action': 'keep'}, expect=400)
