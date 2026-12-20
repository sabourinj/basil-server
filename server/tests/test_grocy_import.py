"""Import from Grocy, with another basil-server (which speaks grocy's API) standing in for grocy."""

import base64
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from basil_server.app import create_app
from basil_server.config import Config
from basil_server.services.grocy_import import NATIVE_FIELDS, TABLES, native_field

from conftest import Api
from test_web import session_api

PNG = base64.b64decode(
	'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')


@pytest.fixture
def grocy(tmp_path, monkeypatch):
	"""The source: a server full of data, reached as http://grocy.test."""
	config = Config(tmp_path / 'grocy')
	app = create_app(config)
	client = TestClient(app, base_url='http://grocy.test')
	key = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	api = Api(client, key)

	fridge = api.get('/objects/locations')[0]['id']
	piece, pack = [q['id'] for q in api.get('/objects/quantity_units')]
	pantry = api.post('/objects/locations', {'name': 'Pantry'})['created_object_id']
	group = api.post('/objects/product_groups', {'name': 'Dairy'})['created_object_id']
	api.post('/objects/userfields', {'entity': 'products', 'name': 'brand', 'caption': 'Brand', 'type': 'text-single-line'})
	api.post('/objects/userfields', {'entity': 'products', 'name': 'label', 'caption': 'Label', 'type': 'file'})

	picture = 'milk.png'
	api.put(f"/files/productpictures/{base64.b64encode(picture.encode()).decode()}", headers={'Content-Type': 'image/png'},
		content=PNG)
	api.put(f"/files/userfiles/{base64.b64encode(b'label.pdf').decode()}", content=b'%PDF-1.4 label')
	milk = api.post('/objects/products', {
		'name': 'Milk', 'location_id': fridge, 'qu_id_purchase': pack, 'qu_id_stock': piece, 'qu_id_consume': piece,
		'qu_id_price': pack, 'min_stock_amount': 2, 'product_group_id': group, 'picture_file_name': picture,
	})['created_object_id']
	api.put(f'/userfields/products/{milk}', {'brand': 'Organic Meadow', 'label': base64.b64encode(b'label.pdf').decode()})
	# grocy's triggers created this product's pack-to-piece conversion (and its inverse) already
	conversion = api.get('/objects/quantity_unit_conversions',
		params={'query[]': [f'product_id={milk}', f'from_qu_id={pack}']})[0]
	api.put(f"/objects/quantity_unit_conversions/{conversion['id']}", {'factor': 4})
	barcode = api.post('/objects/product_barcodes', {'product_id': milk, 'barcode': '4006381333931'})['created_object_id']
	beans = api.post('/objects/products', {'name': 'Beans', 'location_id': pantry, 'qu_id_purchase': piece,
		'qu_id_stock': piece})['created_object_id']
	# The custom fields the Basil apps used before basil-server had columns for them
	api.post('/objects/userfields', {'entity': 'products', 'name': 'leftover', 'caption': 'Leftover', 'type': 'checkbox'})
	api.post('/objects/userfields', {'entity': 'products', 'name': 'do_not_buy', 'caption': 'Do Not Buy', 'type': 'checkbox'})
	api.put(f'/userfields/products/{milk}', {'do_not_buy': '1', 'leftover': '0'})
	api.put(f'/userfields/products/{beans}', {'leftover': '1'})
	# ...and the ones migration 9009 made columns of
	api.post('/objects/userfields', {'entity': 'products', 'name': 'parent_product', 'caption': 'Parent Product',
		'type': 'checkbox'})
	api.post('/objects/userfields', {'entity': 'products', 'name': 'case_item', 'caption': 'Bulk', 'type': 'checkbox'})
	api.post('/objects/userfields', {'entity': 'product_groups', 'name': 'expiration_strategy',
		'caption': 'Expiration Strategy', 'type': 'preset-list'})
	api.post('/objects/userfields', {'entity': 'product_barcodes', 'name': 'auto_print_label',
		'caption': 'Auto Print Label', 'type': 'checkbox'})
	api.put(f'/userfields/products/{milk}', {'case_item': '1'})
	api.put(f'/userfields/products/{beans}', {'parent_product': '1'})
	api.put(f'/userfields/product_groups/{group}', {'expiration_strategy': 'User Entry'})
	api.put(f'/userfields/product_barcodes/{barcode}', {'auto_print_label': '1'})

	api.post(f'/stock/products/{milk}/add', {'amount': 8, 'best_before_date': '2027-01-10', 'price': 1.25})
	api.post(f'/stock/products/{beans}/add', {'amount': 3, 'price': 0.99})
	api.post(f'/stock/products/{milk}/consume', {'amount': 1})
	api.post('/objects/shopping_list', {'product_id': beans, 'amount': 2})

	recipe = api.post('/objects/recipes', {'name': 'Pancakes', 'base_servings': 2})['created_object_id']
	api.post('/objects/recipes_pos', {'recipe_id': recipe, 'product_id': milk, 'amount': 1})
	api.post('/objects/meal_plan', {'day': '2026-12-20', 'type': 'recipe', 'recipe_id': recipe, 'recipe_servings': 2})
	api.post('/objects/tasks', {'name': 'Clean the fridge', 'due_date': '2026-12-21'})

	# Custom entities: one with fields (a text one and a picture), one with fields but a row
	# that has no values set, and one with no fields at all
	api.post('/objects/userentities', {'name': 'pets', 'caption': 'Pets'})
	api.post('/objects/userfields', {'entity': 'userentity-pets', 'name': 'species', 'caption': 'Species',
		'type': 'text-single-line'})
	api.post('/objects/userfields', {'entity': 'userentity-pets', 'name': 'photo', 'caption': 'Photo', 'type': 'image'})
	pets = api.get('/objects/userentities', params={'query[]': 'name=pets'})[0]['id']
	photo = base64.b64encode(b'rex.png').decode()
	api.put(f'/files/userfiles/{photo}', headers={'Content-Type': 'image/png'}, content=PNG)
	rex = api.post('/objects/userobjects', {'userentity_id': pets})['created_object_id']
	api.put(f'/userfields/userentity-pets/{rex}', {'species': 'Dog', 'photo': photo})
	tom = api.post('/objects/userobjects', {'userentity_id': pets})['created_object_id']
	api.put(f'/userfields/userentity-pets/{tom}', {'species': 'Cat'})
	api.post('/objects/userentities', {'name': 'rooms', 'caption': 'Rooms'})
	api.post('/objects/userfields', {'entity': 'userentity-rooms', 'name': 'floor', 'caption': 'Floor',
		'type': 'number'})
	rooms = api.get('/objects/userentities', params={'query[]': 'name=rooms'})[0]['id']
	api.post('/objects/userobjects', {'userentity_id': rooms})
	api.post('/objects/userentities', {'name': 'notes', 'caption': 'Notes'})
	notes = api.get('/objects/userentities', params={'query[]': 'name=notes'})[0]['id']
	api.post('/objects/userobjects', {'userentity_id': notes})

	api.post('/users', {'username': 'kim', 'password': 'kimkimkim'}, expect=204)
	# kim may only add to the shopping list (grocy's permissions; module levels in basil-server)
	kim = [u for u in api.get('/users') if u['username'] == 'kim'][0]['id']
	add = [p for p in api.get('/objects/permission_hierarchy') if p['name'] == 'SHOPPINGLIST_ITEMS_ADD'][0]['id']
	api.put(f'/users/{kim}/permissions', {'permissions': [add]})
	api.put('/user/settings/stock_due_soon_days', {'value': 3})
	return {'client': client, 'config': config, 'key': key, 'api': api, 'milk': milk, 'pets': {'rex': rex, 'tom': tom}}


def rows(db_path, table):
	con = sqlite3.connect(db_path)
	con.row_factory = sqlite3.Row
	try:
		return [dict(r) for r in con.execute(f'SELECT * FROM "{table}" ORDER BY id')]
	finally:
		con.close()


def wait_for(api, timeout=30):
	deadline = time.time() + timeout
	while time.time() < deadline:
		job = api.get('/admin/grocy-import')
		if job['state'] != 'running':
			return job
		time.sleep(0.2)
	raise AssertionError('the import from grocy did not finish')


def test_import_from_grocy(grocy, client, config):
	client.app.state.grocy_http_client = grocy['client']
	admin = session_api(client)
	admin.put(f"/admin/users/{admin.get('/admin/me')['user']['id']}/ai", {'allowed': False})
	# ...and is scan-only here (migration 9008), which grocy has no column for either
	admin.put(f"/admin/users/{admin.get('/admin/me')['user']['id']}/modules", {'scan_only': True}, expect=200)
	own_key = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	body = {'url': 'http://grocy.test/', 'api_key': grocy['key']}
	# A paired Capture (migration 9004)
	code = admin.post('/admin/devices/pairing-code', {'url': 'http://basil.test:9283'})['code']
	device = client.post('/api/basil/devices/pair', json={'code': code, 'hostname': 'pantry-pi'}).json()
	admin.put(f"/admin/devices/{device['device']['id']}", {'settings': {'consume_amount': 2}}, expect=200)
	# ...and a paired Bulk panel (migration 9007: no topic prefix)
	code = admin.post('/admin/devices/pairing-code', {'url': 'http://basil.test:9283'})['code']
	bulk = client.post('/api/basil/devices/pair', json={'code': code, 'kind': 'bulk', 'name': 'Garage'}).json()
	admin.put(f"/admin/devices/{bulk['device']['id']}", {'settings': {'shopping_list_id': 2}}, expect=200)
	# basil-server's own menu order for admin, a name grocy has too
	admin.put('/basil/me/nav', {'items': ['shop', 'scan']}, expect=200)
	admin.put('/basil/me/start', {'screen': 'shop'}, expect=200)
	# ...and how admin's lists are shown (migration 9013): Pets is a list grocy has too, Junk isn't
	admin.post('/objects/userentities', {'name': 'junk', 'caption': 'Junk'})
	pets_here = admin.post('/objects/userentities', {'name': 'pets', 'caption': 'Pets'})['created_object_id']
	admin.put('/basil/me/views', {'stock_sort': 'name', 'entities': {str(pets_here): 'list', str(pets_here - 1): 'tiles'}}, expect=200)

	info = admin.post('/admin/grocy-import/check', body)
	assert info['url'] == 'http://grocy.test'
	assert info['counts']['products'] == 2 and info['counts']['users'] == 2 and info['counts']['recipes'] >= 1

	job = admin.post('/admin/grocy-import', body, expect=202)
	assert job['state'] == 'running'
	job = wait_for(admin)
	assert job['state'] == 'done', job['error']
	assert job['summary']['counts']['files'] == 3

	# Every copied table matches grocy's row for row, ids included: no inverse conversions or
	# meal plan recipes added on the way by grocy's triggers
	# (apart from basil-server's own product columns, filled from grocy's custom fields below)
	def plain(table_rows):
		return [{k: v for k, v in r.items() if k not in NATIVE_FIELDS} for r in table_rows]
	for table in TABLES:
		assert plain(rows(config.db_path, table)) == plain(rows(grocy['config'].db_path, table)), table
	# Custom field values too (grocy's API doesn't say when each was set)
	def values(path):
		return sorted((r['field_id'], r['object_id'], r['value']) for r in rows(path, 'userfield_values'))
	assert values(config.db_path) == values(grocy['config'].db_path)

	# ...and it works through the API: stock, custom fields, caches, pictures and files
	api = Api(client, own_key)  # basil-server's own key still works
	# grocy has no devices: basil-server's stay paired, with their keys and settings
	paired = Api(client, device['api_key']).get('/basil/devices/me/config')
	assert paired['device']['name'] == 'pantry-pi' and paired['settings']['consume_amount'] == 2
	assert paired['user']['username'] == 'admin'
	# admin kept their menu order; grocy's other users have none
	assert admin.get('/basil/me/nav') == {'items': ['shop', 'scan']}
	assert admin.get('/basil/me/start') == {'screen': 'shop'}
	pets_now = next(e['id'] for e in admin.get('/objects/userentities') if e['name'] == 'pets')
	assert admin.get('/basil/me/views') == {'stock_sort': 'name', 'chores_view': None, 'chores_mine': False, 'entities': {str(pets_now): 'list'}}
	assert sqlite3.connect(config.db_path).execute('SELECT COUNT(*) FROM basil_user_preferences').fetchone()[0] == 1
	panel = Api(client, bulk['api_key']).get('/basil/devices/me/config')
	assert panel['device']['kind'] == 'bulk' and panel['mqtt'] is None
	assert panel['settings'] == {'shopping_list_id': 2}
	assert [d['topic_prefix'] for d in admin.get('/admin/devices')] == ['basil/capture', None]
	assert any('2 paired devices stayed paired' in n for n in job['notes'])
	milk = grocy['milk']
	details = api.get(f'/stock/products/{milk}')
	assert details['stock_amount'] == 7
	assert details['last_price'] is not None
	assert api.get(f'/objects/products/{milk}')['userfields']['brand'] == 'Organic Meadow'
	# grocy has no brand column: the Brand custom field fills basil-server's (migration 9003)
	assert api.get(f'/objects/products/{milk}')['brand'] == 'Organic Meadow'
	assert sorted(p['brand'] or '' for p in api.get('/objects/products')) == ['', 'Organic Meadow']
	assert any("Brand: 1 product set from grocy's custom field brand" in n for n in job['notes'])
	flags = {p['name']: (p['leftover'], p['do_not_buy']) for p in api.get('/objects/products')}
	assert sorted(flags.values()) == [(0, 1), (1, 0)]
	# ...and migration 9009's: the Bulk field is found by its caption, a preset by its label
	more = {p['name']: (p['parent_product'], p['bulk']) for p in api.get('/objects/products')}
	assert more == {'Milk': (0, 1), 'Beans': (1, 0)}
	assert [g['expiration_strategy'] for g in api.get('/objects/product_groups')] == ['user_entry']
	assert [b['auto_print_label'] for b in api.get('/objects/product_barcodes')] == [1]
	assert any("Expiration strategy: 1 product group set from grocy's custom field" in n for n in job['notes'])
	assert client.get('/api/files/productpictures/' + base64.b64encode(b'milk.png').decode(),
		headers={'GROCY-API-KEY': own_key}).content == PNG
	assert client.get('/api/files/userfiles/' + base64.b64encode(b'label.pdf').decode(),
		headers={'GROCY-API-KEY': own_key}).content == b'%PDF-1.4 label'
	assert api.get('/recipes/fulfillment')
	assert len(api.get('/objects/meal_plan')) == 1

	# Custom entities: the entities, their rows, the rows' values and a picture in one of them
	assert sorted(e['name'] for e in api.get('/objects/userentities')) == ['notes', 'pets', 'rooms']
	assert len(api.get('/objects/userobjects')) == 4
	rex, tom = grocy['pets']['rex'], grocy['pets']['tom']
	rex_values = api.get(f'/userfields/userentity-pets/{rex}')
	assert rex_values['species'] == 'Dog'
	assert client.get('/api/files/userfiles/' + rex_values['photo'], headers={'GROCY-API-KEY': own_key}).content == PNG
	assert api.get(f'/userfields/userentity-pets/{tom}')['species'] == 'Cat'
	# grocy has no scan or lookup settings: imported fields start without them (migration 9012)
	assert all(f['scan_barcode'] == 0 and f['lookup'] is None for f in api.get('/objects/userfields'))
	assert not api.get(f'/userfields/userentity-pets/{tom}').get('photo')
	# ...and they can still be edited
	api.put(f'/userfields/userentity-pets/{tom}', {'species': 'Tabby cat'})
	assert api.get(f'/userfields/userentity-pets/{tom}')['species'] == 'Tabby cat'

	# Users: grocy's, with basil-server's password for the same name; the rest need one set
	assert sorted(u['username'] for u in api.get('/users')) == ['admin', 'kim']
	assert client.post('/api/admin/login', json={'username': 'kim', 'password': 'kimkimkim'}).status_code == 401
	assert admin.get('/admin/me')['user']['username'] == 'admin'  # still signed in
	assert any('kim' in n for n in job['notes'])
	# grocy has no ai_allowed: admin keeps basil-server's (off), kim gets the default (on)
	users = {u['username']: u['id'] for u in api.get('/users')}
	assert admin.get('/admin/gemini')['allowed_user_ids'] == [users['kim']]
	# ...and the same for scan-only: admin keeps theirs (on), kim gets the default (off)
	assert admin.get(f"/admin/users/{users['admin']}/modules")['scan_only'] is True
	assert admin.get(f"/admin/users/{users['kim']}/modules")['scan_only'] is False
	# grocy's permissions become module levels (migration 9006): kim uses the shopping list and sees the rest
	kim = {m['key']: m['access'] for m in admin.get(f"/admin/users/{users['kim']}/modules")['modules']}
	assert kim['shopping_list'] == 'edit' and kim['stock'] == 'view' and kim[f"entity:{api.get('/objects/userentities')[0]['id']}"] == 'view'
	assert admin.get(f"/admin/users/{users['admin']}/modules")['is_admin'] is True
	assert admin.get('/user/settings/stock_due_soon_days')['value'] in (3, '3')

	# The data from before is in the backup
	backup = config.data_dir / 'backups'
	assert len(list(backup.iterdir())) == 1
	assert (next(backup.iterdir()) / 'grocy.db').exists()
	assert not (config.data_dir / 'grocy-import').exists()


def test_bad_key_or_address_changes_nothing(grocy, client, config):
	client.app.state.grocy_http_client = grocy['client']
	admin = session_api(client)
	before = rows(config.db_path, 'products')
	admin.post('/admin/grocy-import/check', {'url': 'http://grocy.test', 'api_key': 'wrong'}, expect=400)
	admin.post('/admin/grocy-import', {'url': 'http://grocy.test', 'api_key': 'wrong'}, expect=400)
	admin.post('/admin/grocy-import/check', {'url': 'grocy.test', 'api_key': grocy['key']}, expect=400)
	admin.post('/admin/grocy-import/check', {'url': 'http://grocy.test', 'api_key': ''}, expect=400)
	assert rows(config.db_path, 'products') == before
	assert admin.get('/admin/grocy-import')['state'] in ('idle', 'done', 'failed')


def test_needs_a_grocy_admin_key_and_a_basil_admin(grocy, client):
	client.app.state.grocy_http_client = grocy['client']
	source = grocy['api']
	kim_id = next(u['id'] for u in source.get('/users') if u['username'] == 'kim')
	source.put(f'/users/{kim_id}/permissions', {'permissions': []})
	kim_key = Api(grocy['client'], None)
	kim_session = session_api(grocy['client'], 'kim', 'kimkimkim')
	kim_grocy_key = kim_session.post('/admin/api-keys', {'description': 'import'})['api_key']
	del kim_key

	admin = session_api(client)
	res = admin.post('/admin/grocy-import/check', {'url': 'http://grocy.test', 'api_key': kim_grocy_key}, expect=400)
	assert "isn't an admin" in res['error_message']

	# On the basil-server side, only admins may import
	admin.post('/users', {'username': 'lee', 'password': 'leeleelee'}, expect=204)
	lee_id = next(u['id'] for u in admin.get('/users') if u['username'] == 'lee')
	admin.put(f'/users/{lee_id}/permissions', {'permissions': []})
	lee = session_api(client, 'lee', 'leeleelee')
	lee.post('/admin/grocy-import/check', {'url': 'http://grocy.test', 'api_key': grocy['key']}, expect=403)
	lee.get('/admin/grocy-import', expect=403)


def test_native_fields_are_found_by_name_or_caption():
	text, box = 'text-single-line', 'checkbox'
	assert native_field([], 'brand') is None
	assert native_field([{'entity': 'products', 'name': 'brand', 'caption': 'x', 'type': text}], 'brand') == 'brand'
	assert native_field([{'entity': 'products', 'name': 'maker', 'caption': 'Brand ', 'type': text}], 'brand') == 'maker'
	assert native_field([{'entity': 'products', 'name': 'dnb', 'caption': 'Do Not Buy', 'type': box}], 'do_not_buy') == 'dnb'
	assert native_field([{'entity': 'products', 'name': 'leftover', 'caption': 'x', 'type': box}], 'leftover') == 'leftover'
	# only fields of the right type on products, and the name wins over a caption
	assert native_field([{'entity': 'products', 'name': 'brand', 'caption': 'Brand', 'type': box}], 'brand') is None
	assert native_field([{'entity': 'products', 'name': 'leftover', 'caption': 'x', 'type': text}], 'leftover') is None
	assert native_field([{'entity': 'chores', 'name': 'brand', 'caption': 'Brand', 'type': text}], 'brand') is None
	assert native_field([
		{'entity': 'products', 'name': 'b1', 'caption': 'Brand', 'type': text},
		{'entity': 'products', 'name': 'Brand', 'caption': 'Maker', 'type': 'text-multi-line'},
	], 'brand') == 'Brand'
