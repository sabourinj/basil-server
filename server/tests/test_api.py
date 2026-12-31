import base64
import datetime as dt
import io

from PIL import Image

from conftest import Api


def b64(s: str) -> str:
	return base64.b64encode(s.encode()).decode()


# ---------------------------------------------------------------------- auth

def test_requires_a_valid_key(client, api):
	assert client.get('/api/system/info').status_code == 401
	assert client.get('/api/system/info', headers={'GROCY-API-KEY': 'nope'}).status_code == 401
	assert client.get('/api/system/info', headers={'GROCY-API-KEY': api.key}).status_code == 200
	# grocy also accepts the key as a query parameter
	assert client.get('/api/system/info', params={'GROCY-API-KEY': api.key}).status_code == 200


def test_cors_preflight(client):
	res = client.options('/api/stock')
	assert res.status_code == 204
	assert res.headers['access-control-allow-origin'] == '*'


# ---------------------------------------------------------------------- system

def test_system(api):
	info = api.get('/system/info')
	assert info['grocy_version']['Version']
	assert info['db_version'] == 261
	config = api.get('/system/config')
	assert config['CURRENCY'] == 'USD'
	assert config['FEATURE_FLAG_STOCK'] is True
	assert 'changed_time' in api.get('/system/db-changed-time')
	assert api.get('/system/time?offset=60')['offset'] == 60
	assert api.get('/openapi/specification')['openapi']


def test_description_names_each_parameter_once(api):
	"""A route that reads a query parameter as an argument and also describes it in doc() (the dashboard's
	days) lists it once, with doc()'s description: OpenAPI forbids the same parameter twice."""
	spec = api.get('/openapi/specification')
	for path, item in spec['paths'].items():
		for method, op in item.items():
			names = [(p['name'], p['in']) for p in op.get('parameters', []) if 'name' in p]
			assert len(names) == len(set(names)), f'{method.upper()} {path} repeats a parameter: {names}'
	days = [p for p in spec['paths']['/basil/dashboard']['get']['parameters'] if p['name'] == 'days']
	assert days[0]['description'].startswith('How many days')


def test_not_implemented_parts_answer_501(api):
	assert api.get('/calendar/ical', expect=501)
	api.get('/batteries', expect=404)  # Not grocy's batteries at all: custom entities and chores (migration 9014)
	api.get('/tasks', expect=404)  # Nor its tasks: chores do their job (migration 9019)


# ---------------------------------------------------------------------- generic objects

def test_objects_crud_and_filters(api: Api):
	a = api.post('/objects/locations', {'name': 'Pantry'})['created_object_id']
	b = api.post('/objects/locations', {'name': 'Freezer', 'is_freezer': 1})['created_object_id']

	names = [l['name'] for l in api.get('/objects/locations?order=name:asc')]
	assert names == sorted(names)

	assert [l['id'] for l in api.get('/objects/locations?query[]=name=Pantry')] == [a]
	assert [l['id'] for l in api.get('/objects/locations?query[]=name~eez')] == [b]
	assert a not in [l['id'] for l in api.get('/objects/locations?query[]=name!=Pantry')]
	assert len(api.get('/objects/locations?limit=1&order=id:desc')) == 1
	assert api.get('/objects/locations?query[]=is_freezer=1')[0]['id'] == b

	api.put(f'/objects/locations/{a}', {'description': 'Shelf'})
	row = api.get(f'/objects/locations/{a}')
	assert row['description'] == 'Shelf'
	assert row['userfields'] is None  # No userfields defined for locations

	api.delete(f'/objects/locations/{a}')
	assert api.get(f'/objects/locations/{a}', expect=404)['error_message'] == 'Object not found'


def test_object_errors(api):
	assert api.get('/objects/nope', expect=400)['error_message'] == 'Entity does not exist or is not exposed'
	assert api.get('/objects/api_keys', expect=400)  # Not listable
	assert 'error_message' in api.post('/objects/locations', {'no_such_column': 1}, expect=400)
	assert api.get('/objects/locations?order=name:sideways', expect=400)['error_message'] == 'Invalid sort order sideways'
	assert api.get('/objects/locations?order=name;drop', expect=400)


def test_empty_strings_read_back_as_null(api):
	lid = api.post('/objects/locations', {'name': 'Cellar', 'description': ''})['created_object_id']
	assert api.get(f'/objects/locations/{lid}')['description'] is None


def test_userfields(api, product):
	api.post('/objects/userfields', {'entity': 'products', 'name': 'brand', 'caption': 'Brand', 'type': 'text-single-line'})
	listed = api.get('/objects/products')[0]
	assert listed['userfields'] == {'brand': None}

	api.put(f"/userfields/products/{product['id']}", {'brand': 'Acme'})
	assert api.get(f"/userfields/products/{product['id']}") == {'brand': 'Acme'}
	assert api.get(f"/objects/products/{product['id']}")['userfields'] == {'brand': 'Acme'}
	assert api.get('/objects/products')[0]['userfields'] == {'brand': 'Acme'}
	assert api.put(f"/userfields/products/{product['id']}", {'nope': 1}, expect=400)


def _custom_entity(api, name, fields):
	eid = api.post('/objects/userentities', {'name': name, 'caption': name.title()})['created_object_id']
	for i, field in enumerate(fields):
		api.post('/objects/userfields', {'entity': f'userentity-{name}', 'name': field, 'caption': field.title(),
			'type': 'text-single-line', 'sort_number': i})
	return eid


def test_userobjects_come_with_their_values(api):
	library = _custom_entity(api, 'library', ['title', 'author'])
	plants = _custom_entity(api, 'plants', ['species'])
	empty = _custom_entity(api, 'empty', [])

	book = api.post('/objects/userobjects', {'userentity_id': library})['created_object_id']
	api.put(f'/userfields/userentity-library/{book}', {'title': 'Dune', 'author': 'Herbert'})
	no_values = api.post('/objects/userobjects', {'userentity_id': library})['created_object_id']
	half = api.post('/objects/userobjects', {'userentity_id': library})['created_object_id']
	api.put(f'/userfields/userentity-library/{half}', {'title': 'Emma'})
	fern = api.post('/objects/userobjects', {'userentity_id': plants})['created_object_id']
	api.put(f'/userfields/userentity-plants/{fern}', {'species': 'Fern'})
	thing = api.post('/objects/userobjects', {'userentity_id': empty})['created_object_id']

	# Filtered to one entity: every row has every field, null where unset, as /userfields returns them
	rows = api.get(f'/objects/userobjects?query[]=userentity_id={library}&order=id:asc')
	assert [r['id'] for r in rows] == [book, no_values, half]
	assert [r['userfields'] for r in rows] == [
		{'title': 'Dune', 'author': 'Herbert'},
		{'title': None, 'author': None},
		{'title': 'Emma', 'author': None},
	]
	for r in rows:
		assert r['userfields'] == api.get(f"/userfields/userentity-library/{r['id']}")

	# Unfiltered: rows of different entities each get their own entity's fields
	by_id = {r['id']: r['userfields'] for r in api.get('/objects/userobjects')}
	assert by_id[book] == {'title': 'Dune', 'author': 'Herbert'}
	assert by_id[fern] == {'species': 'Fern'}
	assert by_id[thing] == {}  # An entity with no fields still gets a userfields object

	# limit and order still apply
	assert [r['id'] for r in api.get('/objects/userobjects?order=id:desc&limit=2')] == [thing, fern]

	# A single object
	assert api.get(f'/objects/userobjects/{book}')['userfields'] == {'title': 'Dune', 'author': 'Herbert'}
	assert api.get(f'/objects/userobjects/{no_values}')['userfields'] == {'title': None, 'author': None}
	assert api.get(f'/objects/userobjects/{thing}')['userfields'] == {}

	api.delete(f'/objects/userobjects/{half}')
	assert half not in [r['id'] for r in api.get('/objects/userobjects')]


# ---------------------------------------------------------------------- stock

def test_purchase_without_default_due_days_never_expires(api: Api, product):
	loc, qu = product['location_id'], product['qu_id']
	pid = api.post('/objects/products', {
		'name': 'CR2025 Batteries', 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': qu, 'qu_id_price': qu,
	})['created_object_id']
	rows = api.post(f'/stock/products/{pid}/add', {'amount': 6})
	assert rows[0]['best_before_date'] == '2999-12-31'
	# A date the client gives still wins
	rows = api.post(f'/stock/products/{pid}/add', {'amount': 1, 'best_before_date': '2027-03-01'})
	assert rows[0]['best_before_date'] == '2027-03-01'


def test_purchase_consume_open_undo(api: Api, product):
	pid = product['id']
	rows = api.post(f'/stock/products/{pid}/add', {'amount': 3, 'price': 1.5})
	assert len(rows) == 1 and rows[0]['transaction_type'] == 'purchase'
	expected_due = (dt.date.today() + dt.timedelta(days=7)).isoformat()
	assert rows[0]['best_before_date'] == expected_due

	details = api.get(f'/stock/products/{pid}')
	assert details['stock_amount'] == 3
	assert details['product']['name'] == 'Milk'
	assert details['quantity_unit_stock']['id'] == product['qu_id']
	assert details['location']['id'] == product['location_id']

	stock = api.get('/stock')
	assert stock[0]['product_id'] == pid and stock[0]['amount'] == 3 and stock[0]['product']['name'] == 'Milk'

	opened = api.post(f'/stock/products/{pid}/open', {'amount': 1})
	assert opened[0]['transaction_type'] == 'product-opened'
	assert api.get(f'/stock/products/{pid}')['stock_amount_opened'] == 1
	entries = api.get(f'/stock/products/{pid}/entries')
	assert len(entries) == 2 and entries[0]['open'] == 1  # Opened first

	consumed = api.post(f'/stock/products/{pid}/consume', {'amount': 2, 'spoiled': False})
	assert sum(r['amount'] for r in consumed) == -2
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 1

	api.post(f"/stock/transactions/{consumed[0]['transaction_id']}/undo", expect=204)
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 3
	assert api.post(f"/stock/transactions/{consumed[0]['transaction_id']}/undo", expect=400)['error_message']


def test_undoing_a_purchase_keeps_earlier_compacted_purchases(api, product):
	# Same product, same day, same price: grocy compacts these into one stock entry
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 1, 'price': 2})
	last = api.post(f'/stock/products/{pid}/add', {'amount': 1, 'price': 2})
	assert len(api.get(f'/stock/products/{pid}/entries')) == 1
	api.post(f"/stock/transactions/{last[0]['transaction_id']}/undo", expect=204)
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 1


def test_consume_more_than_in_stock_fails_and_changes_nothing(api, product):
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 1})
	err = api.post(f'/stock/products/{pid}/consume', {'amount': 5}, expect=400)
	assert 'cannot be >' in err['error_message']
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 1


def test_by_barcode_and_grocycode(api, product):
	pid = product['id']
	assert api.get('/stock/products/by-barcode/4006381333931')['product']['id'] == pid
	assert api.get('/stock/products/by-barcode/0000', expect=400)['error_message'] == 'No product with barcode 0000 found'

	api.post('/stock/products/by-barcode/4006381333931/add', {'amount': 1, 'best_before_date': '2030-01-01'})
	api.post(f'/stock/products/{pid}/add', {'amount': 1, 'best_before_date': '2029-01-01', 'stock_label_type': 2})
	later = [e for e in api.get(f'/stock/products/{pid}/entries') if e['best_before_date'] == '2030-01-01'][0]

	# A stock entry's Grocycode consumes that entry, not the next one due
	api.post(f"/stock/products/by-barcode/grcy:p:{pid}:{later['stock_id']}/consume", {'amount': 1})
	left = api.get(f'/stock/products/{pid}/entries')
	assert [e['best_before_date'] for e in left] == ['2029-01-01']
	assert left[0]['stock_id'].startswith('x')  # Label per unit

	# Its label again, once that entry is used up: a plain refusal, not a booking of nothing
	for verb in ('consume', 'open'):
		err = api.post(f"/stock/products/by-barcode/grcy:p:{pid}:{later['stock_id']}/{verb}", {'amount': 1}, expect=400)
		assert 'used up or removed' in err['error_message']
	# Nor more than that entry holds
	err = api.post(f"/stock/products/by-barcode/grcy:p:{pid}:{left[0]['stock_id']}/consume", {'amount': 2}, expect=400)
	assert 'only has 1 left' in err['error_message']
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 1


def test_transfer_and_inventory(api, product):
	pid = product['id']
	freezer = api.post('/objects/locations', {'name': 'Freezer', 'is_freezer': 1})['created_object_id']
	api.post(f'/stock/products/{pid}/add', {'amount': 4})
	moved = api.post(f'/stock/products/{pid}/transfer', {'amount': 1, 'location_id_from': product['location_id'], 'location_id_to': freezer})
	assert {r['transaction_type'] for r in moved} == {'transfer_from', 'transfer_to'}
	locations = {l['location_id']: l['amount'] for l in api.get(f'/stock/products/{pid}/locations')}
	assert locations == {product['location_id']: 3, freezer: 1}
	assert len(api.get(f'/stock/locations/{freezer}/entries')) == 1

	api.post(f'/stock/products/{pid}/inventory', {'new_amount': 10})
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 10
	api.post(f'/stock/products/{pid}/inventory', {'new_amount': 2})
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 2
	assert api.post(f'/stock/products/{pid}/inventory', {'new_amount': 2}, expect=400)


def test_edit_stock_entry_and_print_label(api, product):
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 2})
	entry = api.get(f'/stock/products/{pid}/entries')[0]
	rows = api.put(f"/stock/entry/{entry['id']}", {'amount': 5, 'best_before_date': '2031-05-05', 'open': False,
		'purchased_date': entry['purchased_date'], 'location_id': product['location_id']}, expect=200)
	assert {r['transaction_type'] for r in rows} == {'stock-edit-old', 'stock-edit-new'}
	assert api.get(f"/stock/entry/{entry['id']}")['amount'] == 5

	# No printer set up: an error the apps show, not a label that never prints (test_labels.py has the rest)
	assert 'No label printer' in api.get(f"/stock/entry/{entry['id']}/printlabel", expect=400)['error_message']


def test_volatile_and_missing(api, product):
	vol = api.get('/stock/volatile')
	assert [m['id'] for m in vol['missing_products']] == [product['id']]  # min stock 2, none in stock
	assert vol['missing_products'][0]['product']['name'] == 'Milk'
	api.post(f"/stock/products/{product['id']}/add", {'amount': 1, 'best_before_date': '2000-01-01'})
	vol = api.get('/stock/volatile')
	assert [p['product_id'] for p in vol['overdue_products']] == [product['id']]


# ---------------------------------------------------------------------- shopping list

def test_shopping_list(api, product):
	pid = product['id']
	api.post('/stock/shoppinglist/add-product', {'product_id': pid, 'product_amount': 2}, expect=204)
	api.post('/stock/shoppinglist/add-product', {'product_id': pid, 'product_amount': 1}, expect=204)
	items = api.get('/objects/shopping_list')
	assert len(items) == 1 and items[0]['amount'] == 3

	api.post('/stock/shoppinglist/remove-product', {'product_id': pid, 'product_amount': 1}, expect=204)
	assert api.get('/objects/shopping_list')[0]['amount'] == 2

	api.post('/objects/shopping_list', {'note': 'Bread', 'amount': 1, 'shopping_list_id': 1, 'done': 1})
	api.post('/stock/shoppinglist/clear', {'done_only': True}, expect=204)
	assert [i['product_id'] for i in api.get('/objects/shopping_list')] == [pid]
	api.post('/stock/shoppinglist/clear', expect=204)
	assert api.get('/objects/shopping_list') == []

	api.post('/stock/shoppinglist/add-missing-products', expect=204)
	assert api.get('/objects/shopping_list')[0]['amount'] == 2


def test_adding_many_to_the_list_leaves_off_do_not_buy(api, product):
	"""sabourinj/Basil#8: the bulk adds skip a product marked Do Not Buy, as the apps do; adding it on its own still works."""
	snack = api.post('/objects/products', {'name': 'Gummies', 'location_id': product['location_id'],
		'qu_id_purchase': product['qu_id'], 'qu_id_stock': product['qu_id'], 'qu_id_consume': product['qu_id'],
		'qu_id_price': product['qu_id'], 'min_stock_amount': 2, 'do_not_buy': 1})['created_object_id']
	listed = lambda: sorted(i['product_id'] for i in api.get('/objects/shopping_list'))

	api.post('/stock/shoppinglist/add-missing-products', expect=204)
	assert listed() == [product['id']]

	# Overdue (best before) and expired (use by), each with the snack among them
	api.post('/stock/shoppinglist/clear', expect=204)
	api.put(f"/objects/products/{snack}", {'min_stock_amount': 0})
	api.put(f"/objects/products/{product['id']}", {'min_stock_amount': 0})
	for pid in (product['id'], snack):
		api.post(f'/stock/products/{pid}/add', {'amount': 1, 'best_before_date': '2020-01-01'})
	api.post('/stock/shoppinglist/add-overdue-products', expect=204)
	assert listed() == [product['id']]
	api.post('/stock/shoppinglist/clear', expect=204)
	for pid in (product['id'], snack):
		api.put(f'/objects/products/{pid}', {'due_type': 2})
	api.post('/stock/shoppinglist/add-expired-products', expect=204)
	assert listed() == [product['id']]

	api.post('/stock/shoppinglist/add-product', {'product_id': snack, 'product_amount': 1}, expect=204)
	assert listed() == sorted([product['id'], snack])


# ---------------------------------------------------------------------- recipes, meal plan

def test_a_checked_off_item_isnt_on_your_list(api, product):
	"""Migration 9025: a recipe counts what's still to buy on the shopping list, not what's checked off,
	in a recipe nested in another too."""
	queso = api.post('/objects/recipes', {'name': 'Queso', 'base_servings': 1, 'desired_servings': 1})['created_object_id']
	tacos = api.post('/objects/recipes', {'name': 'Taco Night', 'base_servings': 1, 'desired_servings': 1})['created_object_id']
	api.post('/objects/recipes_pos', {'recipe_id': queso, 'product_id': product['id'], 'amount': 1, 'qu_id': product['qu_id']})
	api.post('/objects/recipes_nestings', {'recipe_id': tacos, 'includes_recipe_id': queso, 'servings': 1})
	listed = lambda rid: api.get(f'/recipes/{rid}/fulfillment')['need_fulfilled_with_shopping_list']

	item = api.post('/objects/shopping_list', {'product_id': product['id'], 'amount': 1, 'shopping_list_id': 1})['created_object_id']
	assert (listed(queso), listed(tacos)) == (1, 1)
	api.put(f'/objects/shopping_list/{item}', {'done': 1})
	assert (listed(queso), listed(tacos)) == (0, 0)


def test_recipes_and_meal_plan(api, product):
	rid = api.post('/objects/recipes', {'name': 'Pancakes', 'base_servings': 1, 'desired_servings': 1})['created_object_id']
	api.post('/objects/recipes_pos', {'recipe_id': rid, 'product_id': product['id'], 'amount': 2, 'qu_id': product['qu_id']})
	ful = api.get(f'/recipes/{rid}/fulfillment')
	assert ful['need_fulfilled'] == 0
	assert rid in [r['recipe_id'] for r in api.get('/recipes/fulfillment')]

	api.post(f'/recipes/{rid}/add-not-fulfilled-products-to-shoppinglist', expect=204)
	assert api.get('/objects/shopping_list')[0]['amount'] == 2

	api.post(f"/stock/products/{product['id']}/add", {'amount': 3})
	assert api.get(f'/recipes/{rid}/fulfillment')['need_fulfilled'] == 1
	api.post(f'/recipes/{rid}/consume', expect=204)
	assert api.get(f"/stock/products/{product['id']}")['stock_amount'] == 1

	section = api.post('/objects/meal_plan_sections', {'name': 'Dinner'})['created_object_id']
	today = dt.date.today().isoformat()
	api.post('/objects/meal_plan', {'day': today, 'type': 'recipe', 'recipe_id': rid, 'recipe_servings': 1, 'section_id': section})
	plan = api.get(f'/objects/meal_plan?query[]=day>={today}&query[]=day<={today}')
	assert len(plan) == 1 and plan[0]['recipe_id'] == rid


# ---------------------------------------------------------------------- files

def test_files(api, client):
	img = io.BytesIO()
	Image.new('RGB', (400, 200), 'green').save(img, format='JPEG')
	name = b64('milk.jpg')
	res = client.put(f'/api/files/productpictures/{name}', content=img.getvalue(),
		headers={'GROCY-API-KEY': api.key, 'Content-Type': 'application/octet-stream'})
	assert res.status_code == 204
	assert client.put(f'/api/files/productpictures/{name}', content=b'x', headers={'GROCY-API-KEY': api.key}).status_code == 400

	res = client.get(f'/api/files/productpictures/{name}', headers={'GROCY-API-KEY': api.key})
	assert res.status_code == 200 and res.headers['content-type'] == 'image/jpeg'
	res = client.get(f'/api/files/productpictures/{name}?force_serve_as=picture&best_fit_width=100&best_fit_height=100',
		headers={'GROCY-API-KEY': api.key})
	assert Image.open(io.BytesIO(res.content)).size == (100, 50)

	api.delete(f'/files/productpictures/{name}')
	assert client.get(f'/api/files/productpictures/{name}', headers={'GROCY-API-KEY': api.key}).status_code == 404
	assert api.put(f"/files/nope/{name}", expect=400)


def test_file_names_with_slashes_in_base64(api, client):
	# Basil Web sends btoa(name) without URL-encoding it, and base64 can contain "/"
	name = b64('ÿÿ.png')
	assert '/' in name
	headers = {'GROCY-API-KEY': api.key}
	assert client.put(f'/api/files/userfiles/{name}', content=b'x', headers=headers).status_code == 204
	res = client.get(f'/api/files/userfiles/{name}', headers=headers)
	assert res.status_code == 200 and res.content == b'x'


# ---------------------------------------------------------------------- users and settings

def test_user_and_settings(api):
	me = api.get('/user')
	assert isinstance(me, list) and me[0]['username'] == 'admin'
	settings = api.get('/user/settings')
	assert settings['stock_due_soon_days'] == 5
	api.put('/user/settings/stock_due_soon_days', {'value': '3'})
	assert api.get('/user/settings/stock_due_soon_days') == {'value': '3'}
	api.delete('/user/settings/stock_due_soon_days')
	assert api.get('/user/settings/stock_due_soon_days') == {'value': 5}


def test_a_user_photo_stays_until_changed(api, client):
	api.post('/users', {'username': 'pat', 'password': 'secret', 'first_name': 'Pat', 'last_name': None}, expect=204)
	pat = lambda: [u for u in api.get('/users') if u['username'] == 'pat'][0]  # noqa: E731
	uid = pat()['id']
	img = io.BytesIO()
	Image.new('RGB', (600, 600), 'blue').save(img, format='JPEG')
	name = b64('user-pat.jpg')
	assert client.put(f'/api/files/userpictures/{name}', content=img.getvalue(),
		headers={'GROCY-API-KEY': api.key, 'Content-Type': 'application/octet-stream'}).status_code == 204
	api.put(f'/users/{uid}', {'username': 'pat', 'first_name': 'Pat', 'last_name': None, 'picture_file_name': 'user-pat.jpg'})
	assert pat()['picture_file_name'] == 'user-pat.jpg'
	# A change that leaves the photo out (a new password, from the admin page) keeps it
	api.put(f'/users/{uid}', {'username': 'pat', 'first_name': 'Pat', 'last_name': None, 'password': 'another'})
	assert pat()['picture_file_name'] == 'user-pat.jpg'
	res = client.get(f'/api/files/userpictures/{name}?force_serve_as=picture&best_fit_width=96&best_fit_height=96',
		headers={'GROCY-API-KEY': api.key})
	assert Image.open(io.BytesIO(res.content)).size == (96, 96)
	# null takes it off
	api.put(f'/users/{uid}', {'username': 'pat', 'first_name': 'Pat', 'last_name': None, 'picture_file_name': None})
	assert pat()['picture_file_name'] is None


def test_sign_in_ignores_capitals_in_the_username(api, client):
	api.post('/users', {'username': 'Megan@Example.com', 'password': 'Secret1'}, expect=204)
	login = lambda u, p: client.post('/api/admin/login', json={'username': u, 'password': p})  # noqa: E731
	res = login('megan@example.com', 'Secret1')
	assert res.status_code == 200 and res.json()['user']['username'] == 'Megan@Example.com'
	assert login('MEGAN@EXAMPLE.COM', 'Secret1').status_code == 200
	# The password still has to match exactly
	assert login('megan@example.com', 'secret1').status_code == 401
	# So a name that differs only by capitals would be the same sign-in: refused
	assert 'already taken' in api.post('/users', {'username': 'megan@example.com', 'password': 'x'},
		expect=400)['error_message']
	api.post('/users', {'username': 'pat', 'password': 'x'}, expect=204)
	pat_id = [u for u in api.get('/users') if u['username'] == 'pat'][0]['id']
	api.put(f'/users/{pat_id}', {'username': 'MEGAN@example.com'}, expect=400)
	# Renaming yourself to other capitals is fine
	megan_id = [u for u in api.get('/users') if u['username'] == 'Megan@Example.com'][0]['id']
	api.put(f'/users/{megan_id}', {'username': 'megan@example.com'})
	assert login('Megan@Example.com', 'Secret1').status_code == 200


def test_case_only_twins_from_before_both_still_sign_in(api, client, config):
	from basil_server.db import Database
	from basil_server.services.users import hash_password
	db = Database(config.db_path)
	with db.transaction():
		db.insert('users', {'username': 'Sam', 'password': hash_password('one')})
		db.insert('users', {'username': 'sam', 'password': hash_password('two')})
	db.close()
	login = lambda u, p: client.post('/api/admin/login', json={'username': u, 'password': p})  # noqa: E731
	assert login('Sam', 'one').status_code == 200
	assert login('sam', 'two').status_code == 200
	assert login('SAM', 'one').status_code == 401  # ambiguous: neither is guessed


def test_permissions_are_enforced(api, client, product):
	api.post('/users', {'username': 'basil', 'password': 'secret', 'first_name': 'Basil', 'last_name': None}, expect=204)
	uid = [u for u in api.get('/users') if u['username'] == 'basil'][0]['id']
	api.put(f'/admin/users/{uid}/modules', {'modules': {'stock': 'view'}}, expect=200)

	key = api.post('/admin/api-keys', {'user_id': uid, 'description': 'Basil Web'})['api_key']
	basil = Api(client, key)
	assert basil.get('/user')[0]['username'] == 'basil'
	assert basil.post(f"/stock/products/{product['id']}/add", {'amount': 1}, expect=403)['error_message'] == "You don't have access to change Stock"
	api.put(f'/admin/users/{uid}/modules', {'modules': {'stock': 'edit'}}, expect=200)
	basil.post(f"/stock/products/{product['id']}/add", {'amount': 1})
	basil.post(f"/stock/products/{product['id']}/consume", {'amount': 1})
	# Non-admins only see their own keys
	assert [k['user_id'] for k in basil.get('/admin/api-keys')] == [uid]


# ---------------------------------------------------------------------- API keys

def test_api_key_management(api, client):
	created = api.post('/admin/api-keys', {'description': 'Phone'})
	assert len(created['api_key']) == 48
	listed = api.get('/admin/api-keys')
	assert any(k['id'] == created['id'] and 'api_key' not in k for k in listed)
	# Shown by its end, as the Basil apps show a key: ****1a2b
	preview = next(k['api_key_preview'] for k in listed if k['id'] == created['id'])
	assert preview == '****' + created['api_key'][-4:]

	phone = Api(client, created['api_key'])
	assert phone.get('/system/info')
	api.delete(f"/admin/api-keys/{created['id']}")
	phone.get('/system/info', expect=401)


def test_a_key_is_made_on_first_start_only(tmp_path):
	from fastapi.testclient import TestClient
	from basil_server.app import create_app
	from basil_server.config import Config

	config = Config(tmp_path / 'd')
	with TestClient(create_app(config)) as c:
		key = (config.data_dir / 'initial-api-key.txt').read_text().strip()
		assert c.get('/api/system/info', headers={'GROCY-API-KEY': key}).status_code == 200
	# Keys are made on the admin page after that: a restart doesn't add another
	with TestClient(create_app(config)) as c:
		assert len(Api(c, key).get('/admin/api-keys')) == 1


def test_renaming_keys(api, client):
	"""PUT /admin/api-keys/{id} renames a key (own, or any for an admin); PUT /basil/me/key lets a phone
	name the key it signed in with, unless someone already named it (feature key_names)."""
	assert 'key_names' in api.get('/system/info')['server']['features']
	key = api.post('/admin/api-keys', {'description': 'Phone · 12/19/2026'})
	renamed = api.put(f"/admin/api-keys/{key['id']}", {'description': '  Kitchen   tablet '}, expect=200)
	assert renamed['description'] == 'Kitchen tablet' and renamed['api_key_preview'] == '****' + key['api_key'][-4:]
	api.put(f"/admin/api-keys/{key['id']}", {'description': 3}, expect=400)
	api.put('/admin/api-keys/9999', {'description': 'x'}, expect=404)

	# A phone names its own key: Connect a phone's name, or none, is replaced...
	phone_key = api.post('/admin/api-keys', {'description': 'Phone · 12/19/2026'})
	phone = Api(client, phone_key['api_key'])
	assert phone.put('/basil/me/key', {'name': 'Pixel 8'}, expect=200) == {'renamed': True, 'description': 'Pixel 8'}
	assert next(k for k in api.get('/admin/api-keys') if k['id'] == phone_key['id'])['description'] == 'Pixel 8'
	# ...but not a name someone gave it, including the phone's own earlier one
	assert phone.put('/basil/me/key', {'name': 'Pixel 9'}, expect=200) == {'renamed': False, 'description': 'Pixel 8'}
	unnamed = Api(client, api.post('/admin/api-keys', {})['api_key'])
	assert unnamed.put('/basil/me/key', {'name': 'PDA'}, expect=200)['renamed'] is True
	phone.put('/basil/me/key', {'name': ''}, expect=400)


def test_only_the_owner_or_an_admin_renames_a_key(api, client):
	api.post('/users', {'username': 'sam', 'password': 'samsamsam'}, expect=204)
	sam_id = next(u['id'] for u in api.get('/users') if u['username'] == 'sam')
	sams = api.post('/admin/api-keys', {'user_id': sam_id, 'description': 'Sam phone'})
	admins = api.post('/admin/api-keys', {'description': 'Admin phone'})
	sam = Api(client, sams['api_key'])
	assert sam.put(f"/admin/api-keys/{sams['id']}", {'description': 'Sam Pixel'}, expect=200)['description'] == 'Sam Pixel'
	sam.put(f"/admin/api-keys/{admins['id']}", {'description': 'mine now'}, expect=403)
	# Sam sees just their own keys, as Basil Web's settings list them
	assert [k['id'] for k in sam.get('/admin/api-keys')] == [sams['id']]
