"""Sharing products with Open Food Facts from Activity review (migration 9044, services/off_contribute.py,
sabourinj/Basil#31), and the one User-Agent every call to OFF sends (sabourinj/Basil#49).

OFF here is a fake behind httpx.MockTransport, standing in for its staging server: no test touches the network."""

import base64
import io
import json
import logging
import re
import sqlite3
from urllib.parse import parse_qs

import httpx
import pytest
from PIL import Image

from basil_server.config import VERSION
from test_module_access import _set, _user

PASSWORD = 'pa55-w0rd-secret'
EMAIL = 'kitchen@example.org'
CODE = '4006381333931'  # the product fixture's barcode


def photo(size=(800, 600), fmt='JPEG') -> str:
	buf = io.BytesIO()
	Image.new('RGB', size, (200, 120, 40)).save(buf, fmt)
	return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode()


class FakeOff:
	"""OFF's v2 API: products by barcode, writes, photo uploads and auth.pl. persist=False forgets writes (like a
	replica that hasn't caught up), so the server's own record is all that stops a second send."""

	def __init__(self):
		self.products: dict[str, dict] = {}
		self.requests: list[httpx.Request] = []
		self.persist = True
		self.fail_write = False
		self.fail_upload: set[str] = set()
		self.down = False

	def form(self, request) -> dict:
		body = request.content.decode('latin-1')
		if request.headers.get('content-type', '').startswith('multipart/'):
			return dict(re.findall(r'name="([^"]+)"\r\n\r\n([^\r]*)\r\n', body))
		return {k: v[0] for k, v in parse_qs(body).items()}

	def __call__(self, request: httpx.Request) -> httpx.Response:
		self.requests.append(request)
		if self.down:
			raise httpx.ConnectError('no route to host')
		path = request.url.path
		m = re.fullmatch(r'/api/v2/product/(\d+)\.json', path)
		if m:
			p = self.products.get(m[1])
			return httpx.Response(200, json={'status': 1, 'product': p} if p else {'status': 0, 'status_verbose': 'product not found'})
		form = self.form(request)
		if path == '/cgi/auth.pl':
			ok = form.get('user_id') == 'basil-kitchen' and form.get('password') == PASSWORD
			return httpx.Response(200 if ok else 403, json={'status': 1} if ok else {'status': 0})
		if path == '/cgi/product_jqm2.pl':
			if self.fail_write:
				return httpx.Response(200, json={'status': 0, 'status_verbose': 'no code or invalid code'})
			if self.persist:
				p = self.products.setdefault(form['code'], {'code': form['code']})
				p.update({k: v for k, v in form.items() if k in ('product_name', 'brands', 'quantity', 'lang')})
			return httpx.Response(200, json={'status': 1, 'status_verbose': 'fields saved'})
		if path == '/cgi/product_image_upload.pl':
			field = form['imagefield']
			if field in self.fail_upload:
				return httpx.Response(200, json={'status': 'status not ok', 'error': 'image too small'})
			if self.persist:
				self.products.setdefault(form['code'], {'code': form['code']})[f'image_{field}_url'] = f'https://img/{field}.jpg'
			return httpx.Response(200, json={'status': 'status ok', 'imagefield': field, 'image': {'imgid': 7}})
		return httpx.Response(404)

	def posts(self, path):
		return [r for r in self.requests if r.method == 'POST' and r.url.path == path]


@pytest.fixture
def off(client):
	fake = FakeOff()
	client.app.state.off_http_client = httpx.Client(transport=httpx.MockTransport(fake))
	return fake


@pytest.fixture
def account(api):
	api.put('/admin/settings', {'off_user_id': 'basil-kitchen', 'off_password': PASSWORD, 'off_contact_email': EMAIL,
		'off_staging': True})


def features(api):
	return api.get('/system/info')['server']['features']


def send_body(**kw):
	return {'barcode': CODE, 'product_name': 'Whole Milk', 'brands': 'Happy Cow', 'quantity': '1 l',
		'photos': {'front': photo()}, 'confirmed': True, **kw}


def rows(config):
	con = sqlite3.connect(config.db_path)
	con.row_factory = sqlite3.Row
	out = [dict(r) for r in con.execute('SELECT * FROM basil_off_contributions ORDER BY id')]
	con.close()
	return out


# ------------------------------------------------------------------ the account and the feature

def test_hidden_without_an_account(api, off, product):
	assert 'off_contribute' not in features(api)
	api.get(f"/basil/off/products/{product['id']}", expect=404)
	api.post(f"/basil/off/products/{product['id']}", send_body(), expect=404)
	api.post(f"/basil/off/products/{product['id']}/decline", {}, expect=404)
	assert off.requests == []
	# A username without a password isn't an account either
	api.put('/admin/settings', {'off_user_id': 'basil-kitchen'})
	assert 'off_contribute' not in features(api)
	assert api.get('/admin/off')['configured'] is False


def test_the_account_turns_it_on_and_the_password_never_comes_back(api, client, config, off, account, product):
	assert 'off_contribute' in features(api)
	got = api.get('/admin/off')
	assert got == {'configured': True, 'user_id': 'basil-kitchen', 'source': 'settings', 'contact_email': EMAIL,
		'staging': True, 'server': 'world.openfoodfacts.net', 'user_agent': f'Basil/{VERSION} ({EMAIL})'}
	# Stored on the server only
	assert json.loads((config.data_dir / 'basil-settings.json').read_text())['off_password'] == PASSWORD
	for path in ('/admin/off', '/admin/me', '/system/info', '/system/config', f"/basil/off/products/{product['id']}"):
		assert PASSWORD not in api._call('GET', path, expect=200).text
	# Clearing the username clears the password with it
	api.put('/admin/settings', {'off_user_id': ''})
	assert 'off_password' not in json.loads((config.data_dir / 'basil-settings.json').read_text())
	assert 'off_contribute' not in features(api)


def test_environment_account(api, off, product, monkeypatch):
	monkeypatch.setenv('BASIL_OFF_USER_ID', 'basil-env')
	monkeypatch.setenv('BASIL_OFF_PASSWORD', PASSWORD)
	assert 'off_contribute' in features(api)
	got = api.get('/admin/off')
	assert got['source'] == 'environment' and got['user_id'] == 'basil-env' and got['staging'] is False
	assert got['server'] == 'world.openfoodfacts.org'
	assert got['user_agent'] == f'Basil/{VERSION} (+https://github.com/sabourinj/Basil)'  # no email: the default


def test_bad_settings(api):
	api.put('/admin/settings', {'off_user_id': 'me@example.org'}, expect=400)  # the username, not the email
	api.put('/admin/settings', {'off_contact_email': 'not an email'}, expect=400)
	api.put('/admin/settings', {'off_staging': 'yes'}, expect=400)


def test_sign_in_check(api, config, off, account):
	assert api.post('/admin/off/test') == {'ok': True, 'server': 'world.openfoodfacts.net'}
	api.put('/admin/settings', {'off_password': 'wrong-one'})
	assert api.post('/admin/off/test')['ok'] is False
	off.down = True
	api.post('/admin/off/test', expect=502)


def test_admins_only_for_the_account(api, client, account):
	_, sam = _user(api, client)
	sam.get('/admin/off', expect=403)
	sam.put('/admin/settings', {'off_password': 'x'}, expect=403)


# ------------------------------------------------------------------ the preview

def test_preview_of_a_barcode_off_doesnt_know(api, off, account, product):
	api.put(f"/objects/products/{product['id']}", {'brand': 'Happy Cow'})
	got = api.get(f"/basil/off/products/{product['id']}")
	assert got['server'] == 'world.openfoodfacts.net' and got['offer'] is True
	assert got['prefill'] == {'product_name': 'Milk', 'brands': 'Happy Cow', 'quantity': None}
	[b] = got['barcodes']
	assert b['barcode'] == CODE and b['known'] is False and b['off'] is None
	assert b['missing_fields'] == ['product_name', 'brands', 'quantity']
	assert b['missing_images'] == ['front', 'ingredients', 'nutrition']
	assert b['would_fill'] == {'product_name': 'Milk', 'brands': 'Happy Cow'}
	assert b['contributions'] == [] and b['declined'] is False and b['offer'] is True


def test_preview_of_a_product_off_has_whole(api, off, account, product):
	off.products[CODE] = {'product_name': 'Milk', 'brands': 'X', 'quantity': '1 l', 'image_front_url': 'a',
		'image_ingredients_url': 'b', 'image_nutrition_url': 'c'}
	got = api.get(f"/basil/off/products/{product['id']}")
	assert got['offer'] is False
	assert got['barcodes'][0]['known'] is True and got['barcodes'][0]['missing_fields'] == []


def test_store_labels_and_odd_codes_are_left_out(api, off, account, product):
	api.post('/objects/product_barcodes', {'product_id': product['id'], 'barcode': '2075124005499'})  # a store's label
	api.post('/objects/product_barcodes', {'product_id': product['id'], 'barcode': 'ABC-1'})
	assert [b['barcode'] for b in api.get(f"/basil/off/products/{product['id']}")['barcodes']] == [CODE]
	api.post(f"/basil/off/products/{product['id']}", send_body(barcode='ABC-1'), expect=400)


def test_off_unreachable_in_the_preview(api, off, account, product):
	off.down = True
	[b] = api.get(f"/basil/off/products/{product['id']}")['barcodes']
	assert b['reachable'] is False and b['known'] is None and b['offer'] is False and b['error']


def test_it_needs_manage_on_stock(api, client, off, account, product):
	uid, sam = _user(api, client)
	sam.get(f"/basil/off/products/{product['id']}", expect=403)
	sam.post(f"/basil/off/products/{product['id']}", send_body(), expect=403)
	sam.post(f"/basil/off/products/{product['id']}/decline", {}, expect=403)
	_set(api, uid, stock='manage')
	assert sam.get(f"/basil/off/products/{product['id']}")['offer'] is True


def test_unknown_product(api, off, account):
	api.get('/basil/off/products/99999', expect=404)


# ------------------------------------------------------------------ sending

def test_creates_a_product_off_doesnt_know(api, config, off, account, product):
	got = api.post(f"/basil/off/products/{product['id']}", send_body(photos={'front': photo(), 'nutrition': photo()}))
	assert got['status'] == 'sent' and got['created'] is True and got['server'] == 'world.openfoodfacts.net'
	assert got['fields'] == {'product_name': 'Whole Milk', 'brands': 'Happy Cow', 'quantity': '1 l', 'lang': 'en', 'lc': 'en'}
	assert got['images'] == ['front', 'nutrition'] and got['skipped'] == [] and got['error'] is None
	assert off.products[CODE]['product_name'] == 'Whole Milk'

	[write] = off.posts('/cgi/product_jqm2.pl')
	form = off.form(write)
	assert form['code'] == CODE and form['user_id'] == 'basil-kitchen' and form['password'] == PASSWORD
	assert form['app_name'] == 'Basil' and form['app_version'] == VERSION and form['comment'] == 'Added with Basil'
	# app_uuid tells people apart without saying who: not the user id, the same for the same person
	assert re.fullmatch(r'[0-9a-f]{32}', form['app_uuid'])
	uploads = off.posts('/cgi/product_image_upload.pl')
	assert sorted(off.form(u)['imagefield'] for u in uploads) == ['front', 'nutrition']
	assert {off.form(u)['app_uuid'] for u in uploads} == {form['app_uuid']}
	assert b'imgupload_front' in uploads[0].content
	# Staging, with its published basic auth, and the one User-Agent, on reads and writes alike
	assert {r.url.host for r in off.requests} == {'world.openfoodfacts.net'}
	assert {r.headers['user-agent'] for r in off.requests} == {f'Basil/{VERSION} ({EMAIL})'}
	assert all(r.headers['authorization'] == 'Basic ' + base64.b64encode(b'off:off').decode() for r in off.requests)

	[row] = rows(config)
	assert row['status'] == 'sent' and row['barcode'] == CODE and row['product_id'] == product['id']
	assert row['server'] == 'world.openfoodfacts.net' and row['created_by'] == 1
	assert json.loads(row['fields'])['product_name'] == 'Whole Milk' and sorted(json.loads(row['images'])) == ['front', 'nutrition']
	assert PASSWORD not in json.dumps(row)
	# Nothing left to offer but the ingredients photo
	[b] = api.get(f"/basil/off/products/{product['id']}")['barcodes']
	assert b['known'] is True and b['missing_fields'] == [] and b['missing_images'] == ['ingredients']
	assert b['contributions'][0]['status'] == 'sent' and b['contributions'][0]['created_by_name']


def test_production_when_staging_is_off(api, off, account, product):
	api.put('/admin/settings', {'off_staging': False})
	api.post(f"/basil/off/products/{product['id']}", send_body())
	assert {r.url.host for r in off.requests} == {'world.openfoodfacts.org'}
	assert all('authorization' not in r.headers for r in off.requests)


def test_upsert_fills_only_what_off_lacks(api, config, off, account, product):
	off.products[CODE] = {'code': CODE, 'product_name': 'Milch', 'image_front_url': 'https://img/theirs.jpg'}
	got = api.post(f"/basil/off/products/{product['id']}",
		send_body(photos={'front': photo(), 'ingredients': photo()}))
	assert got['created'] is False and got['status'] == 'sent'
	# The name and front photo OFF has are left alone
	assert got['fields'] == {'brands': 'Happy Cow', 'quantity': '1 l'}
	assert got['images'] == ['ingredients'] and got['skipped'] == ['front', 'product_name']
	form = off.form(off.posts('/cgi/product_jqm2.pl')[0])
	assert 'product_name' not in form and 'lang' not in form and form['brands'] == 'Happy Cow'
	assert [off.form(u)['imagefield'] for u in off.posts('/cgi/product_image_upload.pl')] == ['ingredients']
	assert off.products[CODE]['product_name'] == 'Milch'


def test_upsert_of_photos_alone(api, off, account, product):
	off.products[CODE] = {'code': CODE, 'product_name': 'Milk', 'brands': 'A', 'quantity': '1 l'}
	got = api.post(f"/basil/off/products/{product['id']}", send_body())
	assert got['fields'] == {} and got['images'] == ['front']
	assert off.posts('/cgi/product_jqm2.pl') == []  # no fields to write


def test_a_front_photo_and_the_confirmation_are_required(api, off, account, product):
	url = f"/basil/off/products/{product['id']}"
	api.post(url, send_body(photos={}), expect=400)
	api.post(url, send_body(photos={'nutrition': photo()}), expect=400)
	api.post(url, {k: v for k, v in send_body().items() if k != 'photos'}, expect=400)
	api.post(url, send_body(confirmed=False), expect=400)
	api.post(url, {k: v for k, v in send_body().items() if k != 'confirmed'}, expect=400)
	api.post(url, send_body(photos={'front': photo((300, 100))}), expect=400)  # too small for OFF
	api.post(url, send_body(photos={'front': 'bm90IGFuIGltYWdl'}), expect=400)  # "not an image"
	api.post(url, send_body(photos={'front': photo(), 'back': photo()}), expect=400)
	api.post(url, send_body(product_name=5), expect=400)
	api.post(url, send_body(lang='english'), expect=400)
	assert off.requests == [] or all(r.method == 'GET' for r in off.requests)


def test_a_new_product_needs_a_name(api, off, account, product):
	api.post(f"/basil/off/products/{product['id']}", send_body(product_name=''), expect=400)
	assert off.posts('/cgi/product_jqm2.pl') == []


def test_a_duplicate_send_is_refused(api, config, off, account, product):
	off.persist = False  # OFF still says it doesn't know the barcode: only Basil's record stops it
	api.post(f"/basil/off/products/{product['id']}", send_body())
	res = api.post(f"/basil/off/products/{product['id']}", send_body(), expect=409)
	assert 'already' in res['error_message']
	assert len(off.posts('/cgi/product_jqm2.pl')) == 1 and len(off.posts('/cgi/product_image_upload.pl')) == 1
	# Something new still goes: the nutrition photo, and a corrected quantity
	got = api.post(f"/basil/off/products/{product['id']}", send_body(quantity='1.5 l', photos={'front': photo(), 'nutrition': photo()}))
	assert got['fields'] == {'quantity': '1.5 l', 'lang': 'en', 'lc': 'en'} and got['images'] == ['nutrition']
	assert [r['status'] for r in rows(config)] == ['sent', 'sent']


def test_when_off_already_has_everything(api, off, account, product):
	off.products[CODE] = {'product_name': 'Milk', 'brands': 'A', 'quantity': '1 l', 'image_front_url': 'a'}
	api.post(f"/basil/off/products/{product['id']}", send_body(), expect=409)


def test_a_failed_write_is_recorded_and_can_be_retried(api, config, off, account, product, caplog):
	off.fail_write = True
	with caplog.at_level(logging.WARNING, logger='basil_server'):
		res = api.post(f"/basil/off/products/{product['id']}", send_body(), expect=502)
	assert 'refused' in res['error_message']
	assert PASSWORD not in caplog.text and PASSWORD not in res['error_message']
	[row] = rows(config)
	assert row['status'] == 'failed' and row['error'] and json.loads(row['images']) == {}
	assert off.posts('/cgi/product_image_upload.pl') == []  # no photos after a refused product
	off.fail_write = False
	assert api.post(f"/basil/off/products/{product['id']}", send_body())['status'] == 'sent'


def test_off_down_is_recorded(api, config, off, account, product):
	off.down = True
	api.post(f"/basil/off/products/{product['id']}", send_body(), expect=502)
	[row] = rows(config)
	assert row['status'] == 'failed' and 'reach' in row['error']


def test_a_failed_photo_makes_it_partial_and_a_retry_sends_only_that(api, config, off, account, product):
	off.persist = False
	off.fail_upload = {'nutrition'}
	got = api.post(f"/basil/off/products/{product['id']}", send_body(photos={'front': photo(), 'nutrition': photo()}))
	assert got['status'] == 'partial' and got['images'] == ['front'] and 'nutrition' in got['error']
	off.fail_upload = set()
	again = api.post(f"/basil/off/products/{product['id']}", send_body(photos={'front': photo(), 'nutrition': photo()}))
	assert again['status'] == 'sent' and again['images'] == ['nutrition'] and again['fields'] == {}
	assert sorted(again['skipped']) == ['brands', 'front', 'product_name', 'quantity']
	assert [r['status'] for r in rows(config)] == ['partial', 'sent']


# ------------------------------------------------------------------ Not this one

def test_decline_stops_the_offer(api, config, off, account, product):
	assert api.post(f"/basil/off/products/{product['id']}/decline", {}) == {'barcodes': [CODE]}
	got = api.get(f"/basil/off/products/{product['id']}")
	assert got['offer'] is False and got['barcodes'][0]['declined'] is True
	assert [r['status'] for r in rows(config)] == ['declined']
	assert off.posts('/cgi/product_jqm2.pl') == []
	api.post(f"/basil/off/products/{product['id']}/decline", {'barcode': '123'}, expect=400)


def test_a_deleted_product_keeps_its_record(api, config, off, account, product):
	api.post(f"/basil/off/products/{product['id']}", send_body())
	api.delete(f"/objects/products/{product['id']}")
	[row] = rows(config)
	assert row['product_id'] is None and row['barcode'] == CODE


# ------------------------------------------------------------------ one User-Agent for every call to OFF (#49)

CATALOG_HOSTS = ('world.openfoodfacts.org', 'world.openproductsfacts.org', 'api.upcitemdb.com')


@pytest.fixture
def catalog_requests(client):
	seen = []

	def handle(request):
		seen.append(request)
		return httpx.Response(200, json={'status': 0, 'items': []})

	client.app.state.catalog_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	return seen


def test_reads_send_the_contact_email_to_off_only(api, catalog_requests):
	api.put('/admin/settings', {'off_contact_email': EMAIL})
	api.get('/basil/barcode-lookup/111111', expect=404)
	agents = {r.url.host: r.headers['user-agent'] for r in catalog_requests}
	assert set(agents) == set(CATALOG_HOSTS)
	assert agents['world.openfoodfacts.org'] == agents['world.openproductsfacts.org'] == f'Basil/{VERSION} ({EMAIL})'
	assert agents['api.upcitemdb.com'] == f'Basil/{VERSION} (+https://github.com/sabourinj/Basil)'


def test_reads_without_an_email_send_the_default(api, catalog_requests):
	api.get('/basil/barcode-lookup/111111', expect=404)
	assert {r.headers['user-agent'] for r in catalog_requests} == {f'Basil/{VERSION} (+https://github.com/sabourinj/Basil)'}


def test_grocys_external_lookup_sends_it_too(api, monkeypatch):
	from basil_server.services import barcode_lookup
	seen = {}

	def fake_get(url, params=None, headers=None, timeout=None, **kw):
		seen.update(url=url, agent=headers['User-Agent'])
		return httpx.Response(200, json={'status': 0}, request=httpx.Request('GET', url))

	monkeypatch.setattr(barcode_lookup.httpx, 'get', fake_get)
	api.put('/admin/settings', {'off_contact_email': EMAIL})
	api.get('/stock/barcodes/external-lookup/111111')
	assert 'openfoodfacts.org' in seen['url'] and seen['agent'] == f'Basil/{VERSION} ({EMAIL})'


# ------------------------------------------------------------------ the Stock dashboard (sabourinj/Basil#54)

def off_tile(api):
	stock = next(s for s in api.get('/basil/dashboard?days=30')['sections'] if s['key'] == 'stock')
	return next((k for k in stock['kpis'] if k['key'] == 'off_shared'), None)


def test_dashboard_leaves_it_out_without_an_account(api, off, product):
	assert off_tile(api) is None


def test_dashboard_counts_what_was_shared(api, config, off, account, product):
	tile = off_tile(api)
	assert tile['label'] == 'Shared with Open Food Facts' and tile['value'] == 0 and tile['previous'] == 0
	assert tile['better'] == 'up' and tile['detail'] == '0 photos · 0 in all'

	api.post(f"/basil/off/products/{product['id']}", send_body(photos={'front': photo(), 'nutrition': photo()}))
	api.post(f"/basil/off/products/{product['id']}", send_body(photos={'front': photo(), 'ingredients': photo()}))
	# A decline, a failure and last month's send count only where they should
	con = sqlite3.connect(config.db_path)
	con.execute("INSERT INTO basil_off_contributions (barcode, status, server) VALUES ('0000000000017', 'declined', 'world.openfoodfacts.net')")
	con.execute("INSERT INTO basil_off_contributions (barcode, status, server) VALUES ('0000000000024', 'failed', 'world.openfoodfacts.net')")
	con.execute("INSERT INTO basil_off_contributions (barcode, status, server, images, created) VALUES "
		"('0000000000031', 'sent', 'world.openfoodfacts.net', '{\"front\": {}}', datetime('now', 'localtime', '-40 days'))")
	con.commit()
	con.close()

	tile = off_tile(api)
	assert tile['value'] == 1 and tile['previous'] == 1
	assert tile['detail'] == '3 photos · 2 in all'
	# Staging's tries don't count toward production
	api.put('/admin/settings', {'off_staging': False})
	assert off_tile(api)['value'] == 0


def test_dashboard_keeps_it_after_the_account_goes(api, off, account, product):
	api.post(f"/basil/off/products/{product['id']}", send_body())
	api.put('/admin/settings', {'off_user_id': ''})
	assert 'off_contribute' not in features(api)
	# Still shown: the household shared before
	assert off_tile(api)['value'] == 1
	# It was on staging: production, with no account and nothing shared there, has no figure
	api.put('/admin/settings', {'off_staging': False})
	assert off_tile(api) is None
