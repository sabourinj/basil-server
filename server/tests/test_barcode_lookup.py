"""/api/basil/barcode-lookup: what the public catalogs know about a barcode, unless an admin turned it off."""

import json

import httpx
import pytest

from test_web import session_api

OFF_PRODUCT = {'status': 1, 'product': {
	'product_name': 'Oat Milk', 'brands': 'Oatly', 'categories': 'Plant-based milks', 'quantity': '1 l',
	'image_front_small_url': 'https://images.openfoodfacts.org/oat.jpg'}}
UPC_ITEM = {'code': 'OK', 'total': 1, 'items': [{
	'title': 'AA Batteries 48 pack', 'brand': 'Kirkland', 'category': 'Electronics', 'description': 'Alkaline',
	'size': '48 ct', 'images': ['not-a-url', 'https://upc.example/aa.jpg']}]}


@pytest.fixture
def catalogs(client):
	"""Fake catalogs: 111111 is a food, 222222 a household good, 333333 only UPCitemdb knows, 999999 nobody,
	and 555555 finds every catalog unreachable."""
	seen = []

	def handle(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		host, path = request.url.host, request.url.path
		code = request.url.params.get('upc') or path.rsplit('/', 1)[-1].removesuffix('.json')
		if code == '555555':
			raise httpx.ConnectError('no route')
		if host == 'world.openfoodfacts.org':
			return httpx.Response(200, json=OFF_PRODUCT if code == '111111' else {'status': 0})
		if host == 'world.openproductsfacts.org':
			if code == '222222':
				return httpx.Response(200, json={'status': 1, 'product': {'product_name': '', 'generic_name': 'Dish tabs'}})
			return httpx.Response(404, json={'status': 0})
		if host == 'api.upcitemdb.com':
			return httpx.Response(200, json=UPC_ITEM if code == '333333' else {'code': 'OK', 'total': 0, 'items': []})
		return httpx.Response(500)

	client.app.state.catalog_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	return seen


def features(api):
	return api.get('/system/info')['server']['features']


def test_on_by_default_and_open_food_facts_first(api, catalogs):
	assert 'barcode_lookup' in features(api)
	hit = api.get('/basil/barcode-lookup/111111')
	assert hit == {
		'barcode': '111111', 'source': 'openfoodfacts', 'name': 'Oat Milk', 'brand': 'Oatly',
		'categories': 'Plant-based milks', 'notes': 'Package: 1 l',
		'image_url': 'https://images.openfoodfacts.org/oat.jpg'}
	assert [r.url.host for r in catalogs] == ['world.openfoodfacts.org']


def test_falls_through_to_the_next_catalog(api, catalogs):
	hit = api.get('/basil/barcode-lookup/222222')
	assert hit['source'] == 'openproductsfacts' and hit['name'] == 'Dish tabs' and hit['notes'] == ''

	hit = api.get('/basil/barcode-lookup/333333')
	assert hit['source'] == 'upcitemdb'
	assert hit['name'] == 'AA Batteries 48 pack' and hit['brand'] == 'Kirkland'
	assert hit['categories'] == 'Electronics Alkaline' and hit['notes'] == 'Size: 48 ct'
	assert hit['image_url'] == 'https://upc.example/aa.jpg'


def test_unknown_unreachable_and_not_a_barcode(api, catalogs):
	res = api._call('GET', '/basil/barcode-lookup/999999', expect=404)
	assert 'No catalog knows 999999' in res.json()['error_message']
	assert len(catalogs) == 3

	res = api._call('GET', '/basil/barcode-lookup/555555', expect=502)
	assert "couldn't reach" in res.json()['error_message']

	catalogs.clear()
	api._call('GET', '/basil/barcode-lookup/abc123', expect=400)
	api._call('GET', '/basil/barcode-lookup/12345', expect=400)
	assert catalogs == []


def test_admin_turns_it_off(api, client, config, catalogs):
	admin = session_api(client)
	assert admin.get('/admin/me')['barcode_lookup'] is True
	admin.put('/admin/settings', {'barcode_lookup': 'no'}, expect=400)

	admin.put('/admin/settings', {'barcode_lookup': False})
	assert json.loads((config.data_dir / 'basil-settings.json').read_text())['barcode_lookup'] is False
	assert admin.get('/admin/me')['barcode_lookup'] is False
	assert 'barcode_lookup' not in features(api)
	res = api._call('GET', '/basil/barcode-lookup/111111', expect=404)
	assert 'off on this server' in res.json()['error_message']
	assert catalogs == []

	admin.put('/admin/settings', {'barcode_lookup': True})
	assert 'barcode_lookup' in features(api)
	assert api.get('/basil/barcode-lookup/111111')['name'] == 'Oat Milk'


def test_only_an_admin_changes_it(api, client):
	api.post('/users', {'username': 'kid', 'password': 'kidkidkid'}, expect=204)
	user_id = next(u['id'] for u in api.get('/users') if u['username'] == 'kid')
	api.put(f'/users/{user_id}/permissions', {'permissions': []})
	kid = session_api(client, 'kid', 'kidkidkid')
	kid.put('/admin/settings', {'barcode_lookup': False}, expect=403)
