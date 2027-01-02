"""Adding products below their minimum to a shopping list is one household setting (services/auto_add.py,
sabourinj/Basil#73): set on the admin page, applied whoever changes stock, and read through grocy's user settings."""

import sqlite3

from test_web import session_api

ENABLED = 'shopping_list_auto_add_below_min_stock_amount'
LIST_ID = 'shopping_list_auto_add_below_min_stock_amount_list_id'


def _product(api, name, **more):
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu, **more})['created_object_id']


def _listed(api):
	return {r['product_id']: (float(r['amount']), r['shopping_list_id']) for r in api.get('/objects/shopping_list') if r.get('product_id')}


def _cook(api, client):
	"""A user who may do everything but administer, with no settings of their own."""
	api.post('/users', {'username': 'cook', 'password': 'cookcookcook'}, expect=204)
	cook_id = next(u['id'] for u in api.get('/users') if u['username'] == 'cook')
	perms = [p['id'] for p in api.get('/objects/permission_hierarchy') if p['name'] != 'ADMIN']
	api.put(f'/users/{cook_id}/permissions', {'permissions': perms})
	return session_api(client, 'cook', 'cookcookcook')


def test_off_until_the_admin_turns_it_on(api, client):
	admin = session_api(client)
	assert admin.get('/admin/me')['shopping_auto_add'] == {'enabled': False, 'list_id': 1}
	rice = _product(api, 'Rice', min_stock_amount=2)
	api.post(f'/stock/products/{rice}/add', {'amount': 1})
	assert rice not in _listed(api)


def test_the_household_setting_applies_whoever_changes_stock(api, client):
	admin = session_api(client)
	second = api.post('/objects/shopping_lists', {'name': 'Costco'})['created_object_id']
	rice = _product(api, 'Rice', min_stock_amount=2)
	api.post(f'/stock/products/{rice}/add', {'amount': 3})
	admin.put('/admin/settings', {'shopping_auto_add_below_min': True, 'shopping_auto_add_list_id': second})
	assert admin.get('/admin/me')['shopping_auto_add'] == {'enabled': True, 'list_id': second}

	# Someone else, who never set anything, uses some up
	cook = _cook(api, client)
	cook.post(f'/stock/products/{rice}/consume', {'amount': 2})
	assert _listed(api)[rice] == (1.0, second)


def test_turning_it_on_adds_whats_already_short(api, client):
	water = _product(api, 'Distilled Water', min_stock_amount=2)
	brand = _product(api, 'Refreshe Distilled Water', parent_product_id=water)
	api.post(f'/stock/products/{brand}/add', {'amount': 3})
	soap = _product(api, 'Soap', min_stock_amount=2)
	session_api(client).put('/admin/settings', {'shopping_auto_add_below_min': True})
	listed = _listed(api)
	# A generic product counts its brands' stock
	assert water not in listed
	assert listed[soap] == (2.0, 1)


def test_grocys_user_settings_read_the_household_setting_and_cant_change_it(api, client):
	assert api.get('/user/settings')[ENABLED] is False
	session_api(client).put('/admin/settings', {'shopping_auto_add_below_min': True})
	assert api.get('/user/settings')[ENABLED] is True
	assert api.get(f'/user/settings/{ENABLED}')['value'] is True
	assert api.get(f'/user/settings/{LIST_ID}')['value'] == 1
	refused = api.put(f'/user/settings/{ENABLED}', {'value': False}, expect=400)
	assert 'admin page' in refused['error_message']
	api.delete(f'/user/settings/{LIST_ID}', expect=400)
	# Other settings are still each user's own
	api.put('/user/settings/stock_due_soon_days', {'value': 3}, expect=204)


def test_only_an_admin_sets_it_and_the_list_must_exist(api, client):
	admin = session_api(client)
	admin.put('/admin/settings', {'shopping_auto_add_list_id': 999}, expect=400)
	admin.put('/admin/settings', {'shopping_auto_add_below_min': 'yes'}, expect=400)
	_cook(api, client).put('/admin/settings', {'shopping_auto_add_below_min': True}, expect=403)
	assert admin.get('/admin/me')['shopping_auto_add']['enabled'] is False


def test_a_server_from_before_keeps_what_a_user_had_set(api, client, config):
	"""Until the admin page saves it, the first user who had it on gives the household its value."""
	second = api.post('/objects/shopping_lists', {'name': 'Costco'})['created_object_id']
	db = sqlite3.connect(config.db_path)
	user_id = api.get('/users')[0]['id']
	db.executemany('INSERT INTO user_settings (user_id, key, value) VALUES (?, ?, ?)',
		[(user_id, ENABLED, '1'), (user_id, LIST_ID, str(second))])
	db.commit()
	db.close()
	admin = session_api(client)
	assert admin.get('/admin/me')['shopping_auto_add'] == {'enabled': True, 'list_id': second}
	admin.put('/admin/settings', {'shopping_auto_add_below_min': False})
	assert admin.get('/admin/me')['shopping_auto_add'] == {'enabled': False, 'list_id': second}
