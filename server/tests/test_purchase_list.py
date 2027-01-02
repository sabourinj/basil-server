"""A purchase settles its product's shopping list item: lowers its amount, or ticks it once covered, and undoing
the purchase puts it back (migration 9042, StockService._settle_list_item, sabourinj/Basil#40)."""

from basil_server.services import devices
from conftest import Api
from test_devices import pair
from test_web import session_api


def _item(api, pid, amount=1, list_id=1, qu_id=None):
	body = {'product_id': pid, 'amount': amount, 'shopping_list_id': list_id}
	if qu_id is not None:
		body['qu_id'] = qu_id
	return api.post('/objects/shopping_list', body)['created_object_id']


def _state(api, item_id):
	row = api.get(f'/objects/shopping_list/{item_id}')
	return float(row['amount']), int(row['done'] or 0)


def _buy(api, pid, amount):
	res = api.post(f'/stock/products/{pid}/add', {'amount': amount})
	return res[0]['transaction_id']


def _child(api, product, name='Café Style Milk'):
	return api.post('/objects/products', {
		'name': name, 'location_id': product['location_id'], 'qu_id_purchase': product['qu_id'],
		'qu_id_stock': product['qu_id'], 'qu_id_consume': product['qu_id'], 'qu_id_price': product['qu_id'],
		'parent_product_id': product['id'],
	})['created_object_id']


def test_the_feature_is_advertised(api):
	assert 'purchase_settles_list' in api.get('/system/info')['server']['features']


def test_buying_what_the_list_asks_for_ticks_it_and_undo_unticks(api, product):
	item = _item(api, product['id'], amount=2)
	tid = _buy(api, product['id'], 2)
	# Ticked, with its amount kept: it reads "2 bought"
	assert _state(api, item) == (2, 1)
	api.post(f'/stock/transactions/{tid}/undo', expect=204)
	assert _state(api, item) == (2, 0)


def test_buying_more_than_asked_still_ticks(api, product):
	item = _item(api, product['id'], amount=1)
	_buy(api, product['id'], 3)
	assert _state(api, item) == (1, 1)


def test_a_partial_purchase_lowers_the_amount_and_undo_raises_it(api, product):
	item = _item(api, product['id'], amount=5)
	tid = _buy(api, product['id'], 2)
	assert _state(api, item) == (3, 0)
	# Edited since: undo gives back what the purchase took, and keeps the edit
	api.put(f'/objects/shopping_list/{item}', {'amount': 4})
	api.post(f'/stock/transactions/{tid}/undo', expect=204)
	assert _state(api, item) == (6, 0)


def test_a_child_settles_its_parents_item(api, product):
	item = _item(api, product['id'], amount=1)
	child = _child(api, product)
	tid = _buy(api, child, 1)
	assert _state(api, item) == (1, 1)
	api.post(f'/stock/transactions/{tid}/undo', expect=204)
	assert _state(api, item) == (1, 0)


def test_the_same_product_comes_before_its_parent(api, product):
	parent_item = _item(api, product['id'], amount=1)
	child = _child(api, product)
	child_item = _item(api, child, amount=1)
	_buy(api, child, 1)
	assert _state(api, child_item) == (1, 1)
	assert _state(api, parent_item) == (1, 0)


def test_the_amount_is_converted_to_the_items_unit(api, product):
	# The list asks for 2 packs; a pack is 6 of the stock unit
	pack = api.post('/objects/quantity_units', {'name': 'Six-pack', 'name_plural': 'Six-packs'})['created_object_id']
	api.post('/objects/quantity_unit_conversions', {'from_qu_id': pack, 'to_qu_id': product['qu_id'], 'factor': 6,
		'product_id': product['id']})
	item = _item(api, product['id'], amount=2, qu_id=pack)
	tid = _buy(api, product['id'], 6)
	assert _state(api, item) == (1, 0)
	_buy(api, product['id'], 6)
	assert _state(api, item) == (1, 1)
	# Undoing the first purchase gives back its pack
	api.post(f'/stock/transactions/{tid}/undo', expect=204)
	assert _state(api, item) == (2, 1)


def test_nothing_on_the_list_changes_nothing(api, product):
	other = api.post('/objects/products', {
		'name': 'Bread', 'location_id': product['location_id'], 'qu_id_purchase': product['qu_id'],
		'qu_id_stock': product['qu_id'], 'qu_id_consume': product['qu_id'], 'qu_id_price': product['qu_id'],
	})['created_object_id']
	item = _item(api, other, amount=1)
	note = api.post('/objects/shopping_list', {'note': 'Milk', 'amount': 1, 'shopping_list_id': 1})['created_object_id']
	tid = _buy(api, product['id'], 1)
	assert _state(api, item) == (1, 0)
	assert _state(api, note) == (1, 0)
	api.post(f'/stock/transactions/{tid}/undo', expect=204)
	assert _state(api, item) == (1, 0)


def test_a_ticked_item_is_left_alone_and_others_are_not_settled_by_other_bookings(api, product):
	item = _item(api, product['id'], amount=1)
	api.put(f'/objects/shopping_list/{item}', {'done': 1})
	_buy(api, product['id'], 1)
	assert _state(api, item) == (1, 1)
	# A stock correction isn't a purchase
	fresh = _item(api, product['id'], amount=1)
	api.post(f"/stock/products/{product['id']}/inventory", {'new_amount': 10})
	assert _state(api, fresh) == (1, 0)


def test_the_default_list_comes_first_and_an_item_deleted_since_is_skipped(api, product):
	extra = api.post('/objects/shopping_lists', {'name': 'Costco'})['created_object_id']
	other = _item(api, product['id'], amount=1, list_id=extra)
	default = _item(api, product['id'], amount=1)
	tid = _buy(api, product['id'], 1)
	assert _state(api, default) == (1, 1)
	assert _state(api, other) == (1, 0)
	api.delete(f'/objects/shopping_list/{default}')
	api.post(f'/stock/transactions/{tid}/undo', expect=204)
	assert _state(api, other) == (1, 0)


def test_a_paired_devices_own_list_comes_first(client, api, product):
	devices.cancel_codes()
	admin = session_api(client)
	extra = api.post('/objects/shopping_lists', {'name': 'Pantry'})['created_object_id']
	paired = pair(client, admin, hostname='kitchen-pi')
	admin.put(f"/admin/devices/{paired['device']['id']}", {'settings': {'shopping_list_id': extra}}, expect=200)
	device = Api(client, paired['api_key'])
	default = _item(api, product['id'], amount=1)
	theirs = _item(api, product['id'], amount=1, list_id=extra)
	device.post(f"/stock/products/{product['id']}/add", {'amount': 1})
	assert _state(api, theirs) == (1, 1)
	assert _state(api, default) == (1, 0)
	devices.cancel_codes()
