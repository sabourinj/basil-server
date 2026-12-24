"""GET /api/basil/bulk: what a Basil Bulk panel shows, in one answer (services/bulk.py)."""

from conftest import Api
from test_bulk_devices import admin, no_codes  # noqa: F401  (fixtures)
from test_devices import pair
from test_module_access import _set, _user


def _product(api, product, name, **cols):
	return api.post('/objects/products', {
		'name': name, 'location_id': product['location_id'], 'qu_id_purchase': product['qu_id'],
		'qu_id_stock': product['qu_id'], 'qu_id_consume': product['qu_id'], 'qu_id_price': product['qu_id'], **cols,
	})['created_object_id']


def test_only_active_bulk_products_by_name_with_their_stock(api, product):
	batteries = _product(api, product, 'aaa Batteries', bulk=1, min_stock_amount=12)
	tabs = _product(api, product, 'Dishwasher tabs', bulk=1)
	_product(api, product, 'Old towels', bulk=1, active=0)
	api.post(f'/stock/products/{batteries}/add', {'amount': 48})
	api.post(f'/stock/products/{batteries}/consume', {'amount': 3})
	qu = api.get(f'/objects/quantity_units/{product["qu_id"]}')

	got = api.get('/basil/bulk')['items']
	# Milk isn't bulk, the towels are retired; names sort without regard to case
	assert [i['id'] for i in got] == [batteries, tabs]
	assert got[0] == {'id': batteries, 'name': 'aaa Batteries', 'amount': 45, 'min_stock_amount': 12,
		'unit': qu['name'], 'unit_plural': qu['name_plural'] or qu['name']}
	assert got[1]['amount'] == 0 and got[1]['min_stock_amount'] == 0  # never stocked: a real zero
	# The same count /stock/products/{id} gives, which is what the panel read before
	assert got[0]['amount'] == api.get(f'/stock/products/{batteries}')['stock_amount']
	assert 'bulk_items' in api.get('/system/info')['server']['features']


def test_a_paired_panel_reads_it_with_its_own_key(client, admin, api, product):
	_product(api, product, 'AA Batteries', bulk=1)
	panel = Api(client, pair(client, admin, kind='bulk')['api_key'])
	assert [i['name'] for i in panel.get('/basil/bulk')['items']] == ['AA Batteries']


def test_it_needs_view_on_stock(api, client, product):
	_product(api, product, 'AA Batteries', bulk=1)
	uid, sam = _user(api, client)
	_set(api, uid, stock='none')
	sam.get('/basil/bulk', expect=403)
	_set(api, uid, stock='view')
	assert len(sam.get('/basil/bulk')['items']) == 1


def test_none_marked_is_an_empty_list(api):
	assert api.get('/basil/bulk') == {'items': []}
