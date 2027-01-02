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
	saved = json.loads((config.data_dir / 'basil-settings.json').read_text())
	assert 'barcode_lookup' not in saved and not any(p['on'] for p in saved['barcode_providers'])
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


DEFAULT_ORDER = ['openfoodfacts', 'openproductsfacts', 'upcitemdb']


def write_settings(config, values):
	config.data_dir.mkdir(parents=True, exist_ok=True)
	(config.data_dir / 'basil-settings.json').write_text(json.dumps(values))


def test_the_admins_order_is_asked_in_turn(api, client, catalogs):
	admin = session_api(client)
	me = admin.get('/admin/me')
	assert me['barcode_providers'] == [
		{'id': 'openfoodfacts', 'name': 'Open Food Facts', 'on': True},
		{'id': 'openproductsfacts', 'name': 'Open Products Facts', 'on': True},
		{'id': 'upcitemdb', 'name': 'UPCitemdb', 'on': True}]

	admin.put('/admin/settings', {'barcode_providers': [
		{'id': 'upcitemdb', 'on': True}, {'id': 'openproductsfacts', 'on': True}, {'id': 'openfoodfacts', 'on': True}]})
	assert [p['id'] for p in admin.get('/admin/me')['barcode_providers']] == list(reversed(DEFAULT_ORDER))
	api._call('GET', '/basil/barcode-lookup/999999', expect=404)
	assert [r.url.host for r in catalogs] == ['api.upcitemdb.com', 'world.openproductsfacts.org', 'world.openfoodfacts.org']

	# Open Products Facts now comes before Open Food Facts, and stops at its own hit
	catalogs.clear()
	assert api.get('/basil/barcode-lookup/222222')['source'] == 'openproductsfacts'
	assert [r.url.host for r in catalogs] == ['api.upcitemdb.com', 'world.openproductsfacts.org']


def test_a_catalog_turned_off_is_skipped(api, client, catalogs):
	admin = session_api(client)
	admin.put('/admin/settings', {'barcode_providers': [
		{'id': 'openfoodfacts', 'on': False}, {'id': 'upcitemdb', 'on': True}, {'id': 'openproductsfacts', 'on': False}]})
	me = admin.get('/admin/me')
	assert me['barcode_lookup'] is True
	assert [(p['id'], p['on']) for p in me['barcode_providers']] == [
		('openfoodfacts', False), ('upcitemdb', True), ('openproductsfacts', False)]
	assert 'barcode_lookup' in features(api)

	# Open Food Facts knows 111111, but it's off
	api._call('GET', '/basil/barcode-lookup/111111', expect=404)
	assert [r.url.host for r in catalogs] == ['api.upcitemdb.com']
	assert api.get('/basil/barcode-lookup/333333')['source'] == 'upcitemdb'

	res = api._call('GET', '/basil/barcode-lookup/555555', expect=502)
	assert res.json()['error_message'] == "The server couldn't reach UPCitemdb."

	# Every one off is the same as the old switch off
	admin.put('/admin/settings', {'barcode_providers': [{'id': pid, 'on': False} for pid in DEFAULT_ORDER]})
	assert admin.get('/admin/me')['barcode_lookup'] is False
	assert 'barcode_lookup' not in features(api)
	res = api._call('GET', '/basil/barcode-lookup/333333', expect=404)
	assert 'off on this server' in res.json()['error_message']


def test_barcode_providers_is_checked(client, config):
	admin = session_api(client)
	for bad in ('upcitemdb', [{'id': 'google', 'on': True}], [{'id': 'upcitemdb', 'on': 'yes'}],
	            [{'id': 'upcitemdb', 'on': True}, {'id': 'upcitemdb', 'on': False}]):
		admin.put('/admin/settings', {'barcode_providers': bad}, expect=400)
	# One left out goes last, off
	admin.put('/admin/settings', {'barcode_providers': [{'id': 'upcitemdb', 'on': True}]})
	assert [(p['id'], p['on']) for p in admin.get('/admin/me')['barcode_providers']] == [
		('upcitemdb', True), ('openfoodfacts', False), ('openproductsfacts', False)]


@pytest.mark.parametrize('old, on', [({}, True), ({'barcode_lookup': True}, True), ({'barcode_lookup': False}, False)])
def test_the_old_switch_reads_as_every_catalog(api, client, config, catalogs, old, on):
	"""Before 0.6.1, basil-settings.json had one barcode_lookup switch."""
	write_settings(config, {'public_url': 'https://basil.example.org', **old})
	admin = session_api(client)
	me = admin.get('/admin/me')
	assert me['barcode_lookup'] is on
	assert [(p['id'], p['on']) for p in me['barcode_providers']] == [(pid, on) for pid in DEFAULT_ORDER]
	assert ('barcode_lookup' in features(api)) is on
	if on:
		assert api.get('/basil/barcode-lookup/333333')['source'] == 'upcitemdb'
		assert [r.url.host for r in catalogs] == ['world.openfoodfacts.org', 'world.openproductsfacts.org', 'api.upcitemdb.com']

	# The old switch, sent by an older admin page, keeps the order
	admin.put('/admin/settings', {'barcode_providers': [{'id': 'upcitemdb', 'on': on}, {'id': 'openfoodfacts', 'on': on},
	                                                   {'id': 'openproductsfacts', 'on': on}]})
	admin.put('/admin/settings', {'barcode_lookup': not on})
	saved = json.loads((config.data_dir / 'basil-settings.json').read_text())
	assert saved['public_url'] == 'https://basil.example.org' and 'barcode_lookup' not in saved
	assert saved['barcode_providers'] == [{'id': pid, 'on': not on} for pid in ('upcitemdb', 'openfoodfacts', 'openproductsfacts')]


def test_a_catalog_missing_from_the_saved_list_comes_last_on(client, config):
	"""A catalog a later version adds isn't in an older install's list."""
	write_settings(config, {'barcode_providers': [{'id': 'upcitemdb', 'on': False}, {'id': 'gone', 'on': True},
	                                              {'id': 'openfoodfacts', 'on': True}]})
	me = session_api(client).get('/admin/me')
	assert [(p['id'], p['on']) for p in me['barcode_providers']] == [
		('upcitemdb', False), ('openfoodfacts', True), ('openproductsfacts', True)]


def test_a_gs1_code_asks_about_its_gtin(api, catalogs):
	from urllib.parse import quote
	api.get('/basil/barcode-lookup/' + quote('https://id.gs1.org/01/09506000134352/10/A1?17=270131', safe=''), expect=404)
	api.get('/basil/barcode-lookup/' + quote(']d20109506000134352\x1d10A1', safe=''), expect=404)
	assert catalogs and all('9506000134352' in str(r.url) and 'gs1' not in str(r.url) for r in catalogs)
