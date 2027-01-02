"""Recently added (migration 9034, services/product_review.py): new products wait to be looked over."""

from basil_server.db import Database
from basil_server.services import product_review
from conftest import Api
from test_bulk_devices import admin, no_codes  # noqa: F401  (fixtures)
from test_devices import pair
from test_module_access import _set, _user


def _product(api, product, name, **cols):
	return api.post('/objects/products', {
		'name': name, 'location_id': product['location_id'], 'qu_id_purchase': product['qu_id'],
		'qu_id_stock': product['qu_id'], 'qu_id_consume': product['qu_id'], 'qu_id_price': product['qu_id'], **cols,
	})['created_object_id']


def _ids(api):
	return [i['id'] for i in api.get('/basil/products/recent')['items']]


def test_new_products_wait_newest_first_with_who_made_them(api, client, product):
	uid, sam = _user(api, client)
	_set(api, uid, stock='manage')
	cocoa = _product(sam, product, 'Cocoa', brand='Droste')
	got = api.get('/basil/products/recent')
	assert got['count'] == 2 and [i['id'] for i in got['items']] == [cocoa, product['id']]
	item = got['items'][0]
	assert {k: item[k] for k in ('name', 'brand', 'location_id', 'product_group_id', 'picture_file_name', 'active')} == {
		'name': 'Cocoa', 'brand': 'Droste', 'location_id': product['location_id'], 'product_group_id': None,
		'picture_file_name': None, 'active': True}
	# Sam's key was named "test" (test_module_access._user)
	assert (item['created_by'], item['created_by_name'], item['created_via']) == (uid, 'Sam', 'test')
	assert item['created']
	assert api.get('/basil/products/recent/count') == {'count': 2}
	assert 'product_review' in api.get('/system/info')['server']['features']


def test_how_they_were_connected(client, admin, api, product):
	web = _product(admin, product, 'Made on Basil Web')
	capture = Api(client, pair(client, admin, kind='capture', name='Kitchen')['api_key'])
	scanned = _product(capture, product, 'Scanned in')
	by = {i['id']: i['created_via'] for i in api.get('/basil/products/recent')['items']}
	assert by[web] == 'Basil Web'
	assert by[scanned] == 'Basil Capture · Kitchen'


def test_a_copy_waits_as_new_though_it_keeps_its_originals_date(api, product):
	api.post('/basil/products/recent/reviewed', {'all': True})
	copy = api.post(f'/stock/products/{product["id"]}/copy')['created_object_id']
	got = api.get('/basil/products/recent')['items']
	assert [i['id'] for i in got] == [copy] and got[0]['created_via']


def test_dismissing_some_then_all(api, product):
	a = _product(api, product, 'Apples')
	b = _product(api, product, 'Bread')
	res = api.post('/basil/products/recent/reviewed', {'product_ids': [a, 999999]})
	assert res == {'reviewed': 1, 'count': 2}
	assert _ids(api) == [b, product['id']]
	# Already looked over: nothing more to do
	assert api.post('/basil/products/recent/reviewed', {'product_ids': [a]})['reviewed'] == 0
	assert api.post('/basil/products/recent/reviewed', {'all': True}) == {'reviewed': 2, 'count': 0}
	assert api.get('/basil/products/recent') == {'count': 0, 'items': []}
	# A product made after that waits on its own
	c = _product(api, product, 'Cheese')
	assert _ids(api) == [c]


def test_a_fixed_product_shows_its_fix_and_a_deleted_one_drops_off(api, product):
	a = _product(api, product, 'Ritz Crackers')
	api.put(f'/objects/products/{a}', {'name': 'Crackers', 'brand': 'Ritz'})
	item = api.get('/basil/products/recent')['items'][0]
	assert (item['name'], item['brand']) == ('Crackers', 'Ritz')
	api.delete(f'/objects/products/{a}')
	assert _ids(api) == [product['id']]


def test_bad_requests(api):
	for body in ({}, {'product_ids': []}, {'product_ids': ['1']}, {'product_ids': [True]}, {'all': 'yes'},
			{'product_ids': list(range(1001))}):
		api.post('/basil/products/recent/reviewed', body, expect=400)


def test_it_needs_manage_on_stock(api, client, product):
	uid, sam = _user(api, client)
	for path in ('/basil/products/recent', '/basil/products/recent/count'):
		sam.get(path, expect=403)  # Edit, the default, isn't enough
	sam.post('/basil/products/recent/reviewed', {'all': True}, expect=403)
	_set(api, uid, stock='manage')
	assert sam.get('/basil/products/recent/count') == {'count': 1}
	assert sam.post('/basil/products/recent/reviewed', {'all': True})['reviewed'] == 1


def test_the_backlog_is_the_last_30_days(api, config, product):
	old = _product(api, product, 'Old flour')
	recent = _product(api, product, 'Recent sugar')
	db = Database(config.db_path)
	try:
		with db.transaction():
			db.execute("UPDATE products SET row_created_timestamp = datetime('now', 'localtime', '-31 days') WHERE id = ?", [old])
			db.execute("UPDATE products SET row_created_timestamp = datetime('now', 'localtime', '-29 days') WHERE id = ?", [recent])
			db.execute('DELETE FROM basil_product_review')
			product_review.backfill(db)
	finally:
		db.close()
	got = api.get('/basil/products/recent')['items']
	# Milk was made just now; the 31-day-old flour counts as looked over; nobody's name on any of them
	assert [i['id'] for i in got] == [product['id'], recent]
	assert all(i['created_by'] is None and i['created_via'] is None for i in got)


def test_parent_products_dont_wait(api, product):
	api.post('/basil/products/recent/reviewed', {'all': True})
	parent = _product(api, product, 'Cheese', no_own_stock=1)
	child = _product(api, product, 'Cheddar', parent_product_id=parent)
	got = api.get('/basil/products/recent')
	assert [i['id'] for i in got['items']] == [child] and got['count'] == 1
	assert api.get('/basil/products/recent/count') == {'count': 1}
	# Made a parent later, it drops off; no longer one, it's back, still not looked over
	api.put(f'/objects/products/{child}', {'no_own_stock': 1})
	assert _ids(api) == [] and api.get('/basil/products/recent/count') == {'count': 0}
	api.put(f'/objects/products/{child}', {'no_own_stock': 0})
	assert _ids(api) == [child]


def test_leftovers_dont_wait(api, product):
	api.post('/basil/products/recent/reviewed', {'all': True})
	leftover = _product(api, product, 'Lasagna', leftover=1)
	bought = _product(api, product, 'Ricotta')
	assert _ids(api) == [bought] and api.get('/basil/products/recent/count') == {'count': 1}
	# Marked a leftover after it was made, it drops off too
	api.put(f'/objects/products/{bought}', {'leftover': 1})
	assert _ids(api) == [] and api.get('/basil/products/recent/count') == {'count': 0}
	assert leftover


def test_produce_from_the_picker_doesnt_wait(api, product):
	"""The produce picker makes a product named from the PLU list with its PLU as a barcode: nothing to look over."""
	api.post('/basil/products/recent/reviewed', {'all': True})
	bananas = _product(api, product, 'Bananas', description='PLU 4011')
	api.post('/objects/product_barcodes', {'product_id': bananas, 'barcode': '4011', 'amount': 1})
	organic = _product(api, product, 'Organic Bananas', description='PLU 94011')
	api.post('/objects/product_barcodes', {'product_id': organic, 'barcode': '94011', 'amount': 1})
	# Not PLU codes: a scanned barcode, a 5-digit code not starting with 9, 3 digits, letters
	scanned = _product(api, product, 'Crackers')
	api.post('/objects/product_barcodes', {'product_id': scanned, 'barcode': '0123456789012', 'amount': 1})
	others = []
	for code in ('84011', '401', '40a1'):
		others.append(_product(api, product, f'Thing {code}'))
		api.post('/objects/product_barcodes', {'product_id': others[-1], 'barcode': code, 'amount': 1})
	got = api.get('/basil/products/recent')
	assert sorted(i['id'] for i in got['items']) == sorted([scanned, *others]) and got['count'] == 4
	assert api.get('/basil/products/recent/count') == {'count': 4}
	# Given a PLU later, it drops off too
	api.post('/objects/product_barcodes', {'product_id': scanned, 'barcode': '3107', 'amount': 1})
	assert scanned not in _ids(api) and api.get('/basil/products/recent/count') == {'count': 3}
	# Activity's entries for them don't need a look either
	feed = {e['product_id']: e for e in api.get('/basil/activity?sources=products')['items']}
	assert feed[bananas]['needs_review'] is False and feed[organic]['needs_review'] is False
	assert feed[others[0]]['needs_review'] is True
