"""A recipe's instructions as steps (migration 9023, services/recipe_steps.py), and a recipe made from a meal idea."""

import pytest

from basil_server.services import recipe_steps


@pytest.fixture
def units(api):
	"""The test database's units, and grams and cups, by name."""
	out = {u['name']: u['id'] for u in api.get('/objects/quantity_units')}
	for name, plural in (('Gram', 'Grams'), ('Cup', 'Cups')):
		if name not in out:
			out[name] = api.post('/objects/quantity_units', {'name': name, 'name_plural': plural})['created_object_id']
	return out


@pytest.fixture
def loc(api):
	return api.get('/objects/locations')[0]['id']


def product(api, name, qu, loc):
	return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': qu, 'qu_id_price': qu})['created_object_id']


def recipe(api, name='Pancakes', description=None):
	return api.post('/objects/recipes', {'name': name, 'description': description, 'base_servings': 2, 'type': 'normal'})['created_object_id']


# ------------------------------------------------------------------ description <-> steps

def test_split_reads_paragraphs_lines_and_list_items():
	assert recipe_steps.split('<p>1. Whisk the eggs.</p><p><br></p><p>2) Fry them.</p>') == ['Whisk the eggs.', 'Fry them.']
	assert recipe_steps.split('<ol><li>Boil &amp; salt</li><li>Drain</li></ol>') == ['Boil & salt', 'Drain']
	assert recipe_steps.split('Step 1: Chop\n• Stir\n- Serve') == ['Chop', 'Stir', 'Serve']
	assert recipe_steps.split('Heat 2 tbsp oil<br>Add 3 eggs') == ['Heat 2 tbsp oil', 'Add 3 eggs']
	assert recipe_steps.split(None) == [] and recipe_steps.split('<p><br></p>') == []


def test_render_is_a_numbered_list_that_reads_back():
	steps = ['Mix <flour> & milk', 'Rest 10 minutes\nthen fry']
	html = recipe_steps.render(steps)
	assert html == '<ol><li>Mix &lt;flour&gt; &amp; milk</li><li>Rest 10 minutes<br>then fry</li></ol>'
	assert recipe_steps.render([]) == ''


def test_steps_are_read_from_the_description_until_saved(api):
	rid = recipe(api, description='<p>Mix the batter.</p><p>Fry each pancake.</p>')
	assert api.get(f'/basil/recipes/{rid}/steps') == {'steps': ['Mix the batter.', 'Fry each pancake.'], 'saved': False}


def test_saving_steps_writes_the_description_for_grocy(api):
	rid = recipe(api)
	out = api.put(f'/basil/recipes/{rid}/steps', {'steps': [' Mix the batter. ', '', 'Fry each pancake.\nFlip once.']}, expect=200)
	assert out == {'steps': ['Mix the batter.', 'Fry each pancake.\nFlip once.'], 'saved': True}
	assert api.get(f'/basil/recipes/{rid}/steps') == out
	assert api.get(f'/objects/recipes/{rid}')['description'] == '<ol><li>Mix the batter.</li><li>Fry each pancake.<br>Flip once.</li></ol>'


def test_a_description_edited_elsewhere_wins(api):
	rid = recipe(api)
	api.put(f'/basil/recipes/{rid}/steps', {'steps': ['One', 'Two']}, expect=200)
	api.put(f'/objects/recipes/{rid}', {'description': '<p>Just one step now</p>'})
	assert api.get(f'/basil/recipes/{rid}/steps') == {'steps': ['Just one step now'], 'saved': False}


def test_clearing_steps(api):
	rid = recipe(api)
	api.put(f'/basil/recipes/{rid}/steps', {'steps': ['One']}, expect=200)
	assert api.put(f'/basil/recipes/{rid}/steps', {'steps': []}, expect=200) == {'steps': [], 'saved': False}
	assert not api.get(f'/objects/recipes/{rid}')['description']


def test_bad_steps_are_refused(api):
	rid = recipe(api)
	api.put(f'/basil/recipes/{rid}/steps', {'steps': 'Mix'}, expect=400)
	api.put(f'/basil/recipes/{rid}/steps', {'steps': [1, 2]}, expect=400)
	api.put(f'/basil/recipes/{rid}/steps', {'steps': ['x'] * 101}, expect=400)
	api.get('/basil/recipes/999/steps', expect=404)
	api.put('/basil/recipes/999/steps', {'steps': ['x']}, expect=404)


def test_steps_go_with_a_deleted_recipe_and_come_with_a_copy(api, config):
	rid = recipe(api)
	api.put(f'/basil/recipes/{rid}/steps', {'steps': ['One', 'Two']}, expect=200)
	copy = api.post(f'/recipes/{rid}/copy')['created_object_id']
	assert api.get(f'/basil/recipes/{copy}/steps') == {'steps': ['One', 'Two'], 'saved': True}
	api.delete(f'/objects/recipes/{rid}')
	from basil_server.db import Database
	db = Database(config.db_path)
	try:
		assert db.scalar('SELECT COUNT(*) FROM basil_recipe_steps WHERE recipe_id = ?', [rid]) == 0
		assert db.scalar('SELECT COUNT(*) FROM basil_recipe_steps WHERE recipe_id = ?', [copy]) == 2
	finally:
		db.close()


def test_the_feature_is_listed(api):
	assert 'recipe_steps' in api.get('/system/info')['server']['features']


# ------------------------------------------------------------------ a recipe from a meal idea

def test_find_product_by_stock_item_name_plural_or_ending():
	products = [{'id': 1, 'name': 'Large eggs', 'active': 1}, {'id': 2, 'name': 'Baby spinach', 'active': 1},
		{'id': 3, 'name': 'Tomato', 'active': 1}, {'id': 4, 'name': 'Olive oil', 'active': 1}, {'id': 5, 'name': 'Canola oil', 'active': 1},
		{'id': 6, 'name': 'Berry', 'active': 1}]
	find = recipe_steps.find_product
	assert find(products, 'eggs', 'Large eggs')['id'] == 1
	assert find(products, 'Large Eggs')['id'] == 1
	assert find(products, 'spinach')['id'] == 2
	assert find(products, 'tomatoes')['id'] == 3
	assert find(products, 'berries')['id'] == 6
	assert find(products, 'oil') is None  # two oils: not a guess
	assert find(products, 'leeks') is None


def test_number_reads_everyday_amounts():
	n = recipe_steps._number
	assert n(6) == 6 and n('1.5') == 1.5 and n('1/2') == 0.5 and n('1 1/2') == 1.5 and n('½') == 0.5
	assert n('a pinch') is None and n(0) is None and n(True) is None and n('') is None


def test_recipe_from_an_idea(api, units, loc):
	eggs = product(api, 'Eggs', units['Piece'], loc)
	spinach = product(api, 'Baby spinach', units['Gram'], loc)
	garlic = product(api, 'Garlic', units['Piece'], loc)
	out = api.post('/basil/recipes', {
		'name': 'Spinach omelette', 'servings': 2,
		'steps': ['Whisk 4 eggs.', 'Wilt 200 g spinach.', 'Fold together.'],
		'ingredients': [
			{'name': 'eggs', 'amount': 4, 'unit': '', 'stock_item': 'Eggs', 'from': 'stock'},
			{'name': 'spinach', 'amount': '200', 'unit': 'g', 'from': 'stock'},
			{'name': 'garlic', 'amount': 2, 'unit': 'cloves', 'from': 'stock', 'note': 'minced'},
			{'name': 'feta', 'amount': 1, 'unit': 'cup', 'from': 'buy'},
			{'name': 'salt', 'amount': 'a pinch', 'from': 'staple'},
			{'name': 'water', 'amount': 2, 'unit': 'tbsp', 'from': 'stock'},
			{'name': '  ', 'amount': 1},
		]})
	rid = out['created_object_id']
	by_name = {g['name']: g for g in out['ingredients']}
	assert [g['name'] for g in out['ingredients']] == ['eggs', 'spinach', 'garlic', 'feta', 'salt', 'water']
	assert by_name['eggs']['product_id'] == eggs and not by_name['eggs']['created']
	assert by_name['spinach']['product_id'] == spinach
	assert by_name['garlic']['product_id'] == garlic
	assert by_name['feta']['created'] and by_name['feta']['product_name'] == 'Feta'
	assert by_name['salt']['skipped'] and by_name['water']['skipped']

	r = api.get(f'/objects/recipes/{rid}')
	assert r['name'] == 'Spinach omelette' and float(r['base_servings']) == 2 and float(r['desired_servings']) == 2 and r['type'] == 'normal'
	assert api.get(f'/basil/recipes/{rid}/steps') == {'steps': ['Whisk 4 eggs.', 'Wilt 200 g spinach.', 'Fold together.'], 'saved': True}

	pos = {p['product_id']: p for p in api.get(f'/objects/recipes_pos?query[]=recipe_id={rid}')}
	assert len(pos) == 4
	assert float(pos[eggs]['amount']) == 4 and pos[eggs]['qu_id'] == units['Piece'] and not pos[eggs]['only_check_single_unit_in_stock']
	assert float(pos[spinach]['amount']) == 200 and pos[spinach]['qu_id'] == units['Gram']
	# Cloves aren't a unit garlic converts to: shown as written, only checked to be in stock
	assert pos[garlic]['only_check_single_unit_in_stock'] == 1 and pos[garlic]['variable_amount'] == '2 cloves' and pos[garlic]['note'] == 'minced'
	assert float(pos[garlic]['amount']) == 1 and pos[garlic]['qu_id'] == units['Piece']
	feta = api.get(f"/objects/products/{by_name['feta']['product_id']}")
	assert feta['qu_id_stock'] == units['Cup'] and feta['location_id'] == loc
	assert float(pos[feta['id']]['amount']) == 1 and pos[feta['id']]['qu_id'] == units['Cup']

	# It shows as missing feta, so it can go on the shopping list
	f = api.get(f'/recipes/{rid}/fulfillment')
	assert f['need_fulfilled'] == 0 and int(f['missing_products_count']) >= 1


def test_a_new_product_in_a_unit_it_lacks_goes_on_the_list_once(api, units, loc):
	out = api.post('/basil/recipes', {'name': 'Salad', 'ingredients': [{'name': 'parsley', 'amount': 2, 'unit': 'bunches', 'from': 'buy'}]})
	made = out['ingredients'][0]
	assert made['created']
	parsley = api.get(f"/objects/products/{made['product_id']}")
	assert parsley['qu_id_stock'] == units['Piece']
	pos = api.get(f"/objects/recipes_pos?query[]=recipe_id={out['created_object_id']}")[0]
	assert pos['variable_amount'] == '2 bunches' and float(pos['amount']) == 1
	api.post(f"/recipes/{out['created_object_id']}/add-not-fulfilled-products-to-shoppinglist", {}, expect=204)
	listed = [i for i in api.get('/objects/shopping_list') if i['product_id'] == parsley['id']]
	assert len(listed) == 1 and float(listed[0]['amount']) == 1


def test_recipe_from_an_idea_uses_a_unit_conversion(api, units, loc):
	flour = product(api, 'Flour', units['Gram'], loc)
	api.post('/objects/quantity_unit_conversions', {'from_qu_id': units['Gram'], 'to_qu_id': units['Cup'], 'factor': 0.008, 'product_id': flour})
	out = api.post('/basil/recipes', {'name': 'Bread', 'ingredients': [{'name': 'flour', 'amount': 2, 'unit': 'cups', 'from': 'staple'}]})
	pos = api.get(f"/objects/recipes_pos?query[]=recipe_id={out['created_object_id']}")[0]
	assert pos['qu_id'] == units['Cup'] and float(pos['amount']) == pytest.approx(250)


def test_recipe_from_an_idea_is_checked(api):
	api.post('/basil/recipes', {'name': ''}, expect=400)
	api.post('/basil/recipes', {'name': 'X', 'servings': 0}, expect=400)
	api.post('/basil/recipes', {'name': 'X', 'steps': 'Mix'}, expect=400)
	api.post('/basil/recipes', {'name': 'X', 'ingredients': ['eggs']}, expect=400)
	assert not [r for r in api.get('/objects/recipes') if r['name'] == 'X']
