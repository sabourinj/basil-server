"""GS1 2D codes (services/gs1.py): GS1 Digital Link QR codes and Data Matrix codes find the product by the GTIN
inside, while a plain UPC works exactly as before.

gs1_cases.json is a copy of the hub's contract/gs1_cases.json, which basil-web's and basil-android's readers
are tested against too; the hub's contract tests check that this copy matches."""

import json
from datetime import date
from pathlib import Path

import pytest

from basil_server.services import gs1

CASES = json.loads((Path(__file__).parent / 'gs1_cases.json').read_text(encoding='utf-8'))
TODAY = date.fromisoformat(CASES['today'])


@pytest.mark.parametrize('case', CASES['cases'], ids=[c['name'] for c in CASES['cases']])
def test_shared_cases(case):
	assert gs1.parse(case['code'], TODAY) == case['expected']


def test_barcode_forms():
	assert gs1.barcode_forms('012345678905') == ['00012345678905', '0012345678905', '012345678905']
	assert gs1.barcode_forms('9506000134352') == ['09506000134352', '9506000134352']
	assert gs1.barcode_forms('96385074') == ['00000096385074', '0000096385074', '000096385074', '96385074']
	assert gs1.barcode_forms('10012345678902') == ['10012345678902']


def _product(api, name):
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	return api.post('/objects/products', {
		'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': qu, 'qu_id_price': qu,
	})['created_object_id']


def _path(code):
	from urllib.parse import quote
	return quote(code, safe='')


def test_scans_find_the_product_by_its_gtin(api):
	cereal = _product(api, 'Cereal')
	# Stored as a scanner read its UPC-A: the 13-digit EAN form
	api.post('/objects/product_barcodes', {'product_id': cereal, 'barcode': '0012345678905'})
	assert 'gs1_codes' in api.get('/system/info')['server']['features']

	for code in [
		'https://id.gs1.org/01/00012345678905',
		'https://brand.example.com/01/00012345678905/10/LOT7?17=270131',
		']d2010001234567890517270131' + '10ABC\x1d21XYZ',
		'\x1d0100012345678905',
		'(01)00012345678905(15)270200',
	]:
		assert api.get(f'/stock/products/by-barcode/{_path(code)}')['product']['id'] == cereal, code

	# A Data Matrix sent as Capture sends it, unencoded but for what the HTTP client must encode
	assert api.get('/stock/products/by-barcode/]d2010001234567890517270131')['product']['id'] == cereal

	# The by-barcode actions too
	api.post(f'/stock/products/by-barcode/{_path("https://id.gs1.org/01/00012345678905")}/add', {'amount': 2})
	assert float(api.get(f'/stock/products/{cereal}')['stock_amount']) == 2
	api.post(f'/stock/products/by-barcode/{_path("]d20100012345678905")}/consume', {'amount': 1})
	assert float(api.get(f'/stock/products/{cereal}')['stock_amount']) == 1

	# The plain UPC still works, a bad check digit and a marketing QR code don't find it
	assert api.get('/stock/products/by-barcode/0012345678905')['product']['id'] == cereal
	api.get(f'/stock/products/by-barcode/{_path("https://id.gs1.org/01/00012345678906")}', expect=400)
	api.get(f'/stock/products/by-barcode/{_path("https://example.com/promo?gtin=00012345678905")}', expect=400)


def test_a_gs1_code_is_saved_as_its_gtin(api):
	soup = _product(api, 'Soup')
	new_id = api.post('/objects/product_barcodes', {'product_id': soup, 'barcode': 'https://id.gs1.org/01/09506000134352/10/A1'})['created_object_id']
	assert api.get(f'/objects/product_barcodes/{new_id}')['barcode'] == '9506000134352'
	api.put(f'/objects/product_barcodes/{new_id}', {'barcode': '(01)04006381333931(17)270131'})
	assert api.get(f'/objects/product_barcodes/{new_id}')['barcode'] == '4006381333931'
	# Anything else is saved as it is
	api.put(f'/objects/product_barcodes/{new_id}', {'barcode': '4006381333931'})
	assert api.get(f'/objects/product_barcodes/{new_id}')['barcode'] == '4006381333931'
