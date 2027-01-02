"""A recipe's text-only ingredients (migration 9045, services/recipe_text_ingredients.py), a recipe imported without
making products, generic products before brands, and a count labelled with its ingredient's word."""

import pytest

from basil_server.services import recipe_steps


@pytest.fixture
def units(api):
	out = {u['name']: u['id'] for u in api.get('/objects/quantity_units')}
	for name, plural in (('Gram', 'Grams'), ('Pack', 'Packs')):
		if name not in out:
			out[name] = api.post('/objects/quantity_units', {'name': name, 'name_plural': plural})['created_object_id']
	return out


@pytest.fixture
def loc(api):
	return api.get('/objects/locations')[0]['id']


def product(api, name, qu, loc, **more):
	return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': qu, 'qu_id_price': qu, **more})['created_object_id']


def recipe(api, name='Tacos'):
	return api.post('/objects/recipes', {'name': name, 'base_servings': 2, 'type': 'normal'})['created_object_id']


def db_count(config, sql, args):
	from basil_server.db import Database
	db = Database(config.db_path)
	try:
		return db.scalar(sql, args)
	finally:
		db.close()


# ------------------------------------------------------------------ the list

def test_saving_and_reading_text_ingredients(api):
	rid = recipe(api)
	assert api.get(f'/basil/recipes/{rid}/text-ingredients') == {'ingredients': []}
	out = api.put(f'/basil/recipes/{rid}/text-ingredients', {'ingredients': [
		{'name': ' tortillas ', 'amount_text': '6', 'note': 'warmed'}, {'name': '', 'amount_text': '1'}, {'name': 'lime'}]}, expect=200)
	assert out == {'ingredients': [{'name': 'tortillas', 'amount_text': '6', 'note': 'warmed'}, {'name': 'lime', 'amount_text': None, 'note': None}]}
	assert api.get(f'/basil/recipes/{rid}/text-ingredients') == out
	assert api.put(f'/basil/recipes/{rid}/text-ingredients', {'ingredients': []}, expect=200) == {'ingredients': []}


def test_bad_lists_are_refused(api):
	rid = recipe(api)
	api.put(f'/basil/recipes/{rid}/text-ingredients', {'ingredients': 'tortillas'}, expect=400)
	api.put(f'/basil/recipes/{rid}/text-ingredients', {'ingredients': ['tortillas']}, expect=400)
	api.put(f'/basil/recipes/{rid}/text-ingredients', {'ingredients': [{'name': 'x' * 121}]}, expect=400)
	api.put('/basil/recipes/999999/text-ingredients', {'ingredients': []}, expect=404)
	api.get('/basil/recipes/999999/text-ingredients', expect=404)


def test_they_come_with_a_copy_and_go_with_a_deleted_recipe(api, config):
	rid = recipe(api)
	api.put(f'/basil/recipes/{rid}/text-ingredients', {'ingredients': [{'name': 'tortillas', 'amount_text': '6'}]}, expect=200)
	copy = api.post(f'/recipes/{rid}/copy')['created_object_id']
	assert api.get(f'/basil/recipes/{copy}/text-ingredients')['ingredients'] == [{'name': 'tortillas', 'amount_text': '6', 'note': None}]
	api.delete(f'/objects/recipes/{rid}')
	assert db_count(config, 'SELECT COUNT(*) FROM basil_recipe_text_ingredients WHERE recipe_id = ?', [rid]) == 0
	assert db_count(config, 'SELECT COUNT(*) FROM basil_recipe_text_ingredients WHERE recipe_id = ?', [copy]) == 1


def test_the_shared_page_lists_them(api, client):
	rid = recipe(api)
	api.put(f'/basil/recipes/{rid}/text-ingredients', {'ingredients': [{'name': 'tortillas', 'amount_text': '6', 'note': 'warmed'}]}, expect=200)
	token = api.put(f'/basil/recipes/{rid}/share', expect=200)['token']
	shared = client.get(f'/api/basil/shared/{token}').json()
	assert shared['ingredients'][-1] == {'name': 'tortillas', 'amount': 0, 'unit': None, 'unit_plural': None,
		'amount_text': '6', 'note': 'warmed', 'group': None}


def test_the_feature_is_listed(api):
	assert 'recipe_text_ingredients' in api.get('/system/info')['server']['features']


# ------------------------------------------------------------------ generic products

def test_find_product_links_a_brand_through_its_generic_product():
	products = [{'id': 1, 'name': 'Eggs', 'active': 1, 'no_own_stock': 1}, {'id': 2, 'name': 'Large Brown Eggs', 'active': 1, 'parent_product_id': 1},
		{'id': 3, 'name': 'Kirkland eggs', 'active': 1, 'parent_product_id': 1}, {'id': 4, 'name': 'Tortillas', 'active': 1},
		{'id': 5, 'name': 'Milk', 'active': 1}, {'id': 6, 'name': 'Milk', 'active': 1}, {'id': 7, 'name': 'Whole milk', 'active': 1, 'parent_product_id': 6},
		{'id': 8, 'name': 'Old cheese', 'active': 0}, {'id': 9, 'name': 'Cheddar', 'active': 1, 'parent_product_id': 8}]
	find = recipe_steps.find_product
	assert find(products, 'eggs', 'Large Brown Eggs')['id'] == 1
	assert find(products, 'eggs')['id'] == 1
	assert find(products, 'brown eggs')['id'] == 1  # ends the brand's name
	assert find(products, 'tortillas')['id'] == 4  # no generic: the product itself
	assert find(products, 'milk')['id'] == 6  # of two named Milk, the generic one
	assert find(products, 'cheddar')['id'] == 9  # an inactive generic isn't used


def test_a_recipe_links_the_generic_product(api, units, loc):
	eggs = product(api, 'Eggs', units['Piece'], loc, no_own_stock=1)
	product(api, 'Large Brown Eggs', units['Piece'], loc, parent_product_id=eggs)
	out = api.post('/basil/recipes', {'name': 'Omelette', 'ingredients': [{'name': 'eggs', 'amount': 3, 'stock_item': 'Large Brown Eggs', 'from': 'stock'}]})
	assert out['ingredients'][0]['product_id'] == eggs


# ------------------------------------------------------------------ importing without making products

def test_an_import_makes_no_products_and_keeps_the_rest_as_text(api, units, loc):
	before = len(api.get('/objects/products'))
	out = api.post('/basil/recipes', {'name': 'Fish tacos', 'create_products': False, 'ingredients': [
		{'name': 'cod', 'amount': 400, 'unit': 'g', 'from': 'buy', 'note': 'skinless'},
		{'name': 'lime', 'amount': 1, 'unit': '', 'from': 'buy'},
		{'name': 'salt', 'amount': 'a pinch', 'from': 'staple'},
	]})
	assert len(api.get('/objects/products')) == before
	by_name = {g['name']: g for g in out['ingredients']}
	assert by_name['cod'] == {'name': 'cod', 'product_id': None, 'product_name': None, 'created': False, 'skipped': False, 'text': True}
	assert by_name['lime']['text'] and by_name['salt']['skipped'] and not by_name['salt']['text']
	rid = out['created_object_id']
	assert api.get(f'/basil/recipes/{rid}/text-ingredients')['ingredients'] == [
		{'name': 'cod', 'amount_text': '400 g', 'note': 'skinless'}, {'name': 'lime', 'amount_text': '1', 'note': None}]
	assert api.get(f'/objects/recipes_pos?query[]=recipe_id={rid}') == []


def test_create_products_is_checked(api):
	api.post('/basil/recipes', {'name': 'X', 'create_products': 'no'}, expect=400)


def test_a_count_reads_with_the_ingredients_word(api, units, loc):
	tortillas = product(api, 'Tortillas', units['Pack'], loc)
	out = api.post('/basil/recipes', {'name': 'Quesadillas', 'create_products': False,
		'ingredients': [{'name': 'tortillas', 'amount': 6, 'unit': '', 'stock_item': 'Tortillas', 'from': 'stock'}]})
	pos = api.get(f"/objects/recipes_pos?query[]=recipe_id={out['created_object_id']}")[0]
	assert pos['product_id'] == tortillas
	# No unit for one tortilla: one pack is checked, and it reads "6 tortillas", not a bare 6
	assert pos['only_check_single_unit_in_stock'] == 1 and float(pos['amount']) == 1 and pos['variable_amount'] == '6 tortillas'
