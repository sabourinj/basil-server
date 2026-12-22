"""Store labels (services/variable_measure.py): every package of a deli or meat counter item has its own
barcode, with its price or weight inside, and scanning any of them finds the product by the item."""

import httpx
import pytest

from basil_server.services import variable_measure as vm

# Real labels: three EAN-13 (20 + item + price) and two UPC-A (2 + item + price)
SAMPLES = {
	'2071355002047': '2071355',   # CARANDO Sandwich Pepperoni
	'2075124005499': '2075124',   # Land o Lakes White American
	'2062638004995': '2062638',   # Chef Salad W/Egg Medium
	'216382322269': '216382',     # Chicken Pot Pie
	'218146417822': '218146',     # Beef Pot Roast
}


def with_check(body: str) -> str:
	total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
	return body + str((10 - total % 10) % 10)


@pytest.mark.parametrize('code', SAMPLES)
def test_reads_the_samples(code):
	assert vm.item(code) == SAMPLES[code]


def test_upc_a_read_as_ean_13():
	assert vm.item('0216382322269') == '216382'


@pytest.mark.parametrize('code', [
	'4006381333931',   # an ordinary EAN-13
	'049705573891',    # an ordinary UPC-A
	'2071355002048',   # a bad check digit
	'216382322268',
	'412345678905',    # UPC-A 4: in-store codes without a price
	'grcy:p:1',
	'',
	'20713550020',
])
def test_leaves_other_codes_alone(code):
	assert vm.item(code) is None


def _product(api, name):
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	return api.post('/objects/products', {
		'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': qu, 'qu_id_price': qu,
	})['created_object_id']


def test_another_package_scans_to_the_product(api):
	salad = _product(api, 'Chef Salad W/Egg Medium')
	pie = _product(api, 'Chicken Pot Pie')
	api.post('/objects/product_barcodes', {'product_id': salad, 'barcode': '2062638004995'})
	api.post('/objects/product_barcodes', {'product_id': pie, 'barcode': '216382322269'})
	assert 'variable_measure' in api.get('/system/info')['server']['features']

	# The package it was added with, another salad at $5.25, and another pie read with the leading 0
	assert api.get('/stock/products/by-barcode/2062638004995')['product']['id'] == salad
	other_salad = with_check('206263800525')
	details = api.get(f'/stock/products/by-barcode/{other_salad}')
	assert details['product']['id'] == salad
	assert 'basil_variable_measure' not in details  # the price inside isn't read
	assert api.get(f'/stock/products/by-barcode/0{with_check("21638231840")}')['product']['id'] == pie

	# The by-barcode actions find it too
	api.post(f'/stock/products/by-barcode/{other_salad}/add', {'amount': 1})
	assert api.get(f'/stock/products/{salad}')['stock_amount'] == 1
	api.post(f'/stock/products/by-barcode/{with_check("206263800499")}/consume', {'amount': 1})
	assert api.get(f'/stock/products/{salad}')['stock_amount'] == 0

	# A different item from the same counter isn't it
	api.get(f'/stock/products/by-barcode/{with_check("206263900499")}', expect=400)


def test_an_exact_barcode_wins_and_otherwise_the_newest(api, config):
	"""Two products can only share an item if their barcodes were there before this version."""
	from basil_server.db import Database
	first = _product(api, 'Pot Roast, old')
	second = _product(api, 'Pot Roast')
	api.post('/objects/product_barcodes', {'product_id': first, 'barcode': '218146417822'})
	# Straight into the database, as an older server would have let it be
	db = Database(config.db_path)
	with db.transaction():
		db.insert('product_barcodes', {'product_id': second, 'barcode': with_check('21814641999')})
	db.close()
	assert api.get('/stock/products/by-barcode/218146417822')['product']['id'] == first
	assert api.get(f'/stock/products/by-barcode/{with_check("21814641500")}')['product']['id'] == second


def test_a_second_product_cant_take_the_item(api):
	pepperoni = _product(api, 'CARANDO Sandwich Pepperoni')
	other = _product(api, 'Pepperoni')
	api.post('/objects/product_barcodes', {'product_id': pepperoni, 'barcode': '2071355002047'})

	err = api.post('/objects/product_barcodes', {'product_id': other, 'barcode': with_check('207135500311')}, expect=400)
	assert 'CARANDO Sandwich Pepperoni' in err['error_message']
	# The same product can have another package's barcode
	api.post('/objects/product_barcodes', {'product_id': str(pepperoni), 'barcode': with_check('207135500311')})

	# Nor can a barcode be moved or changed onto the item
	row = api.post('/objects/product_barcodes', {'product_id': other, 'barcode': '4006381333931'})['created_object_id']
	api.put(f'/objects/product_barcodes/{row}', {'barcode': with_check('207135500999')}, expect=400)
	first = api.get('/objects/product_barcodes?query[]=barcode=2071355002047')[0]
	api.put(f"/objects/product_barcodes/{first['id']}", {'product_id': other}, expect=400)
	api.put(f"/objects/product_barcodes/{first['id']}", {'note': 'deli'})


@pytest.fixture
def catalogs(client):
	seen = []

	def handle(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		return httpx.Response(200, json={'status': 1, 'product': {'product_name': 'Wrong'}})

	client.app.state.catalog_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	return seen


def test_catalogs_arent_asked(api, catalogs):
	from basil_server.services import catalogs as catalog_service

	res = api._call('GET', '/basil/barcode-lookup/2075124005499', expect=404)
	assert "store's own label" in res.json()['error_message']
	assert catalogs == []

	class NoNetwork:
		def get(self, *a, **kw):
			raise AssertionError('a catalog was asked')

	assert catalog_service.lookup('216382322269', NoNetwork()) == (None, False)
