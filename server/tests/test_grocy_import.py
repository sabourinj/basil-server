"""Import from Grocy, with another basil-server (which speaks grocy's API) standing in for grocy."""

import base64
import json
import shutil
import sqlite3
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from basil_server.app import create_app
from basil_server.config import Config
from basil_server.services.grocy_import import NATIVE_FIELDS, TABLES, native_field

from conftest import Api
from test_off_contribute import FakeOff
from test_web import session_api

PNG = base64.b64decode(
	'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==')


@pytest.fixture
def grocy(tmp_path, monkeypatch, migrated_db):
	"""The source: a server full of data, reached as http://grocy.test. Its database starts as a copy of the
	migrated one (conftest.py), as the test's own does."""
	config = Config(tmp_path / 'grocy')
	config.data_dir.mkdir(parents=True)
	shutil.copyfile(migrated_db, config.db_path)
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
	# A meal idea as the apps plan one on grocy: its steps, AI flag and picture in custom fields
	api.post('/objects/userfields', {'entity': 'meal_plan', 'name': 'instructions', 'caption': 'Instructions',
		'type': 'text-multi-line'})
	api.post('/objects/userfields', {'entity': 'meal_plan', 'name': 'ai_generated', 'caption': 'AI Generated', 'type': 'checkbox'})
	api.post('/objects/userfields', {'entity': 'meal_plan', 'name': 'picture', 'caption': 'Picture', 'type': 'image'})
	stored = base64.b64encode(b'basil-0a1b2c3d4e5f.jpg').decode()
	api.put(f'/files/userfiles/{stored}', headers={'Content-Type': 'image/png'}, content=PNG)
	idea = api.post('/objects/meal_plan', {'day': '2026-12-21', 'type': 'note', 'note': 'Chili night'})['created_object_id']
	api.put(f'/userfields/meal_plan/{idea}', {'instructions': 'Brown the beef.\nSimmer.', 'ai_generated': '1',
		'picture': stored + '_' + base64.b64encode(b'Chili night.jpg').decode()})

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


class GrocyWithEquipment:
	"""The stand-in grocy's client, plus what basil-server no longer has and grocy does: equipment,
	batteries, their charge cycles, the equipment manuals and tasks (empty unless given). answers replaces
	what the stand-in says for a path (a user's permissions, say)."""

	def __init__(self, client, equipment=(), batteries=(), cycles=(), manuals=None, tasks=(), answers=None):
		self.client = client
		self.objects = {'equipment': list(equipment), 'batteries': list(batteries), 'battery_charge_cycles': list(cycles),
			'tasks': list(tasks)}
		self.manuals = manuals or {}
		self.answers = answers or {}

	def get(self, url, headers=None):
		path = url.split('/api', 1)[1]
		request = httpx.Request('GET', url)
		if path in self.answers:
			return httpx.Response(200, content=json.dumps(self.answers[path]), request=request)
		for table, listed in self.objects.items():
			if path == f'/objects/{table}':
				return httpx.Response(200, content=json.dumps(listed), request=request)
		if path.startswith('/files/equipmentmanuals/'):
			name = base64.b64decode(path.rsplit('/', 1)[1]).decode()
			if name in self.manuals:
				return httpx.Response(200, content=self.manuals[name], request=request)
			return httpx.Response(404, content=b'{}', request=request)
		return self.client.get(url, headers=headers)

	def close(self):
		pass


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
	client.app.state.grocy_http_client = GrocyWithEquipment(grocy['client'])  # none of either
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

	# What Basil remembers of its own data (migrations 9036, 9041 and 9042): a leftover eaten and deleted, the meal one marked
	con = sqlite3.connect(config.db_path)
	con.execute("INSERT INTO basil_removed_products (id, name, qu_id_stock, leftover) VALUES (9999, 'Old chili', 1, 1)")
	con.execute("INSERT INTO basil_leftover_meals (transaction_id, meal_plan_id) VALUES ('old', 9999)")
	# ...and the list item a purchase settled (9042)
	con.execute("INSERT INTO basil_purchase_list_items (transaction_id, shopping_list_row_id, amount, ticked) VALUES ('old', 9999, 0, 1)")
	# ...and a product shared with Open Food Facts (9044): the imported milk has that barcode
	con.execute("INSERT INTO basil_off_contributions (product_id, barcode, status) VALUES (1, '4006381333931', 'sent')")
	con.commit()
	con.close()
	# A recipe shared as a public link (migration 9043)
	shared_id = admin.post('/objects/recipes', {'name': 'Shared soup', 'base_servings': 2, 'type': 'normal'})['created_object_id']
	old_token = admin.put(f'/basil/recipes/{shared_id}/share', expect=200)['token']
	# ...with a text-only ingredient (migration 9045)
	admin.put(f'/basil/recipes/{shared_id}/text-ingredients', {'ingredients': [{'name': 'bay leaf'}]}, expect=200)

	info = admin.post('/admin/grocy-import/check', body)
	assert info['url'] == 'http://grocy.test'
	assert not any('equipment' in w or 'batter' in w or 'task' in w for w in info['warnings'])
	assert info['counts']['products'] == 2 and info['counts']['users'] == 2 and info['counts']['recipes'] >= 1

	job = admin.post('/admin/grocy-import', body, expect=202)
	assert job['state'] == 'running'
	job = wait_for(admin)
	assert job['state'] == 'done', job['error']
	assert job['summary']['counts']['files'] == 4  # the meal idea's picture is the 4th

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
	assert admin.get('/basil/me/views') == {'stock_sort': 'name', 'stock_view': None, 'chores_view': None, 'chores_mine': False, 'plan_days': None, 'entities': {str(pets_now): 'list'}}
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
	assert len(api.get('/objects/meal_plan')) == 2
	# grocy has no meal plan columns: its custom fields fill basil-server's (migration 9039), picture file and all
	idea = next(m for m in api.get('/objects/meal_plan') if m['type'] == 'note')
	assert (idea['instructions'], idea['ai_generated'], idea['picture_file_name']) == \
		('Brown the beef.\nSimmer.', 1, 'basil-0a1b2c3d4e5f.jpg')
	assert client.get('/api/files/userfiles/' + base64.b64encode(b'basil-0a1b2c3d4e5f.jpg').decode(),
		headers={'GROCY-API-KEY': own_key}).content == PNG
	assert any("Picture file name: 1 meal plan entry set from grocy's custom field picture" in n for n in job['notes'])

	# Custom entities: the entities, their rows, the rows' values and a picture in one of them. grocy had no
	# equipment or batteries, so there's no custom entity or chore for them either
	assert sorted(e['name'] for e in api.get('/objects/userentities')) == ['notes', 'pets', 'rooms']
	assert api.get('/objects/chores') == []
	assert not any('equipment' in n.lower() or 'batteries' in n.lower() or 'task' in n.lower() for n in job['notes'])
	assert len(api.get('/objects/userobjects')) == 4
	rex, tom = grocy['pets']['rex'], grocy['pets']['tom']
	rex_values = api.get(f'/userfields/userentity-pets/{rex}')
	assert rex_values['species'] == 'Dog'
	assert client.get('/api/files/userfiles/' + rex_values['photo'], headers={'GROCY-API-KEY': own_key}).content == PNG
	assert api.get(f'/userfields/userentity-pets/{tom}')['species'] == 'Cat'
	# grocy has no scan or lookup settings: imported fields start without them (migration 9012)
	assert all(f['scan_barcode'] == 0 and f['lookup'] is None for f in api.get('/objects/userfields'))
	# ...nor item labels: no code prefix, nothing on the label, no item codes (migration 9015)
	assert all(e['code_prefix'] is None and e['code_next'] == 1 for e in api.get('/objects/userentities'))
	# ...and their cards show item codes, as every list's did (migration 9018)
	assert all(e['codes_on_cards'] == 1 for e in api.get('/objects/userentities'))
	assert all(f['on_label'] == 0 for f in api.get('/objects/userfields'))
	assert all(o['basil_code'] is None for o in api.get('/objects/userobjects'))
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
	# grocy has no Mine (migration 9038): nobody comes out with it, and the rebuilt table takes it afterwards
	assert 'mine' not in kim.values()
	levels = lambda: sqlite3.connect(config.db_path).execute('SELECT module, access FROM basil_module_access').fetchall()
	assert 'mine' not in {a for _, a in levels()}
	pets = f"entity:{api.get('/objects/userentities')[0]['id']}"
	admin.put(f"/admin/users/{users['kim']}/modules", {'modules': {'chores': 'mine', pets: 'mine'}}, expect=200)
	assert {m for m, a in levels() if a == 'mine'} == {'chores', pets}
	assert admin.get('/user/settings/stock_due_soon_days')['value'] in (3, '3')

	# ...means nothing to grocy's data: none of it is left, nor any of the products the import replaced
	con = sqlite3.connect(config.db_path)
	assert con.execute('SELECT COUNT(*) FROM basil_removed_products').fetchone()[0] == 0
	assert con.execute('SELECT COUNT(*) FROM basil_leftover_meals').fetchone()[0] == 0
	assert con.execute('SELECT COUNT(*) FROM basil_purchase_list_items').fetchone()[0] == 0
	# Grocy has no sharing: imported recipes start unshared, and the link shared before stops working
	assert con.execute('SELECT COUNT(*) FROM basil_recipe_shares').fetchone()[0] == 0
	# Grocy's ingredients are all products': nothing imported is text-only
	assert con.execute('SELECT COUNT(*) FROM basil_recipe_text_ingredients').fetchone()[0] == 0
	# Grocy has no Open Food Facts record: nothing imported counts as shared, so the milk is offered again
	assert con.execute('SELECT COUNT(*) FROM basil_off_contributions').fetchone()[0] == 0
	con.close()
	assert client.get(f'/api/basil/shared/{old_token}').status_code == 404
	normal = [r for r in api.get('/objects/recipes') if r['type'] == 'normal']
	assert normal and all(api.get(f"/basil/recipes/{r['id']}/share")['shared'] is False for r in normal)
	# ...and, with an Open Food Facts account, the imported milk (a barcode OFF doesn't know) is offered
	client.app.state.off_http_client = httpx.Client(transport=httpx.MockTransport(FakeOff()))
	admin.put('/admin/settings', {'off_user_id': 'basil-kitchen', 'off_password': 'secret-pw'})
	milk_id = [b['product_id'] for b in api.get('/objects/product_barcodes') if b['barcode'] == '4006381333931'][0]
	offered = admin.get(f'/basil/off/products/{milk_id}')
	assert offered['offer'] is True and offered['barcodes'][0]['contributions'] == []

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


def test_import_converts_equipment_and_batteries(grocy, client, config):
	"""grocy's equipment and batteries become custom entities, and a battery with a charge interval a chore,
	as migration 9014 converts them."""
	source = grocy['api']
	source.post('/objects/userfields', {'entity': 'equipment', 'name': 'serial', 'caption': 'Serial number',
		'type': 'text-single-line', 'show_as_column_in_tables': 1})
	# A name Basil's own fields take: it moves as description_grocy
	source.post('/objects/userfields', {'entity': 'equipment', 'name': 'description', 'caption': 'Notes',
		'type': 'text-single-line'})
	source.post('/objects/userfields', {'entity': 'batteries', 'name': 'chemistry', 'caption': 'Chemistry',
		'type': 'text-single-line'})
	grocy_ids = {(f['entity'], f['name']) for f in source.get('/objects/userfields')}
	assert ('equipment', 'serial') in grocy_ids
	client.app.state.grocy_http_client = GrocyWithEquipment(grocy['client'],
		equipment=[
			{'id': 1, 'name': 'Drill', 'description': 'Cordless, 18 V', 'instruction_manual_file_name': 'a1b2_drill manual.pdf',
				'row_created_timestamp': '2025-03-01 10:00:00', 'userfields': {'serial': 'D-42', 'description': 'Garage shelf'}},
			{'id': 2, 'name': 'Ladder', 'description': None, 'instruction_manual_file_name': 'gone.pdf', 'userfields': None},
		],
		batteries=[
			{'id': 3, 'name': 'AA pack', 'description': 'Eneloop', 'used_in': 'TV remote', 'charge_interval_days': 30,
				'active': 1, 'userfields': {'chemistry': 'NiMH'}},
			{'id': 4, 'name': 'Spare 9V', 'description': None, 'used_in': None, 'charge_interval_days': 0, 'active': 1,
				'userfields': None},
		],
		cycles=[
			{'id': 1, 'battery_id': 3, 'tracked_time': '2026-11-01 08:00:00', 'undone': 0},
			{'id': 2, 'battery_id': 3, 'tracked_time': '2026-12-01 09:30:00', 'undone': 0},
			{'id': 3, 'battery_id': 3, 'tracked_time': '2026-12-10 07:00:00', 'undone': 1},
		],
		manuals={'a1b2_drill manual.pdf': b'%PDF-1.4 drill'})
	admin = session_api(client)
	# The check says what will happen to them before anything is copied
	info = admin.post('/admin/grocy-import/check', {'url': 'http://grocy.test', 'api_key': grocy['key']})
	assert any("2 pieces of equipment and 2 batteries" in w and 'custom entity Equipment' in w
		and 'each of the 1 battery with a charge interval gets a chore' in w for w in info['warnings']), info['warnings']
	admin.post('/admin/grocy-import', {'url': 'http://grocy.test', 'api_key': grocy['key']}, expect=202)
	job = wait_for(admin)
	assert job['state'] == 'done', job['error']
	own_key = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	api = Api(client, own_key)

	entities = {e['name']: e for e in api.get('/objects/userentities')}
	assert entities['equipment']['caption'] == 'Equipment' and entities['batteries']['caption'] == 'Batteries'
	fields = {(f['entity'], f['name']): f for f in api.get('/objects/userfields')}
	assert [f['name'] for f in sorted((f for f in fields.values() if f['entity'] == 'userentity-equipment'),
		key=lambda f: f['sort_number'])] == ['name', 'description', 'manual', 'description_grocy', 'serial']
	assert fields[('userentity-equipment', 'manual')]['type'] == 'file'
	assert fields[('userentity-equipment', 'serial')]['caption'] == 'Serial number'
	assert fields[('userentity-equipment', 'serial')]['show_as_column_in_tables'] == 1
	assert [f['name'] for f in sorted((f for f in fields.values() if f['entity'] == 'userentity-batteries'),
		key=lambda f: f['sort_number'])] == ['name', 'description', 'used_in', 'charge_interval_days', 'last_charged',
		'charges', 'chemistry']
	# grocy's own custom fields on equipment and batteries aren't copied as they were
	assert not any(entity in ('equipment', 'batteries') for entity, _ in fields)

	items = {o['userfields']['name']: o for o in api.get('/objects/userobjects') if 'name' in o['userfields']}
	# Batteries keep their grocy label's code, so old stickers still scan; equipment had no labels
	assert items['AA pack']['basil_code'] == 'grcy:b:3' and items['Spare 9V']['basil_code'] == 'grcy:b:4'
	assert items['Drill']['basil_code'] is None
	assert api.get('/basil/items/by-code/grcy:b:3')['object']['userfields']['name'] == 'AA pack'
	assert fields[('userentity-batteries', 'name')]['on_label'] == 1
	drill = items['Drill']['userfields']
	assert drill['description'] == 'Cordless, 18 V' and drill['serial'] == 'D-42'
	assert drill['description_grocy'] == 'Garage shelf'
	assert items['Drill']['row_created_timestamp'] == '2025-03-01 10:00:00'
	stored, shown = drill['manual'].split('_')
	assert base64.b64decode(shown).decode() == 'drill manual.pdf'
	assert client.get('/api/files/userfiles/' + stored, headers={'GROCY-API-KEY': own_key}).content == b'%PDF-1.4 drill'
	assert items['Ladder']['userfields']['manual'] is None
	assert any('gone.pdf' in n for n in job['notes'])

	aa = items['AA pack']['userfields']
	assert aa == {'name': 'AA pack', 'description': 'Eneloop', 'used_in': 'TV remote', 'charge_interval_days': '30',
		'last_charged': '2026-12-01', 'charges': '2', 'chemistry': 'NiMH'}
	spare = items['Spare 9V']['userfields']
	assert spare['charges'] == '0' and spare['charge_interval_days'] is None and spare['last_charged'] is None

	# Only the battery with an interval gets a chore, done last at its last charge
	chores = api.get('/objects/chores')
	assert [c['name'] for c in chores] == ['Charge AA pack']
	assert chores[0]['period_type'] == 'daily' and chores[0]['period_interval'] == 30
	assert [(r['tracked_time'], r['undone']) for r in api.get('/objects/chores_log')] == [('2026-12-01 09:30:00', 0)]
	due = api.get('/chores')[0]
	assert due['next_estimated_execution_time'] == '2026-12-31 09:30:00'
	assert any('custom entity Batteries' in n and 'chore' in n for n in job['notes'])
	# Everyone starts at the default level on them, as on any new custom entity... except that grocy's
	# custom entities, these among them, get their levels from grocy's permissions on import
	kim = next(u['id'] for u in api.get('/users') if u['username'] == 'kim')
	levels = {m['key']: m['access'] for m in admin.get(f'/admin/users/{kim}/modules')['modules']}
	assert levels[f"entity:{entities['equipment']['id']}"] == 'view'
	assert 'equipment' not in levels and 'batteries' not in levels


def test_import_leaves_tasks_behind(grocy, client, config):
	"""Basil has no Tasks (migration 9019): grocy's tasks, task categories, custom fields on tasks, permissions
	for them and task settings aren't copied, and the check and the notes say how many tasks were left."""
	source = grocy['api']
	source.post('/objects/userfields', {'entity': 'tasks', 'name': 'room', 'caption': 'Room', 'type': 'text-single-line'})
	kim = next(u['id'] for u in source.get('/users') if u['username'] == 'kim')
	kept = source.get(f'/users/{kim}/permissions')
	assert kept
	# grocy's ids for TASKS and TASKS_MARK_COMPLETED, which basil-server's permission_hierarchy no longer has
	gone = [{'id': 900, 'user_id': kim, 'permission_id': 9001}, {'id': 901, 'user_id': kim, 'permission_id': 9002}]
	settings = {**source.get('/user/settings'), 'tasks_due_soon_days': 2, 'calendar_color_tasks': '#000000'}
	client.app.state.grocy_http_client = GrocyWithEquipment(grocy['client'],
		tasks=[
			{'id': 1, 'name': 'Clean the fridge', 'due_date': '2026-12-21', 'done': 0, 'category_id': 1, 'userfields': {'room': 'Kitchen'}},
			{'id': 2, 'name': 'Call the plumber', 'done': 1, 'userfields': None},
		],
		answers={f'/users/{kim}/permissions': kept + gone, '/user/settings': settings})
	admin = session_api(client)
	body = {'url': 'http://grocy.test', 'api_key': grocy['key']}
	info = admin.post('/admin/grocy-import/check', body)
	assert any("grocy has 2 tasks, which Basil doesn't have: they won't be copied" in w for w in info['warnings']), info['warnings']
	assert 'tasks' not in info['counts']
	admin.post('/admin/grocy-import', body, expect=202)
	job = wait_for(admin)
	assert job['state'] == 'done', job['error']
	assert any("grocy's 2 tasks weren't imported: Basil has no Tasks" in n for n in job['notes']), job['notes']
	assert 'tasks' not in job['summary']['counts']

	names = {r[0] for r in sqlite3.connect(config.db_path).execute("SELECT name FROM sqlite_master")}
	assert not names & {'tasks', 'task_categories', 'tasks_current'}
	assert not [f for f in rows(config.db_path, 'userfields') if f['entity'] == 'tasks']
	own = [r['permission_id'] for r in rows(config.db_path, 'user_permissions') if r['user_id'] == kim]
	assert sorted(own) == sorted(p['permission_id'] for p in kept)
	keys = {r['key'] for r in rows(config.db_path, 'user_settings')}
	assert not keys & {'tasks_due_soon_days', 'calendar_color_tasks'}


def test_imported_products_may_share_a_name_afterwards(grocy, client, config):
	"""grocy's names are unique, so migration 9037 has nothing to fill; once imported, a second product may
	take an imported product's name, and the imported one keeps its id and barcodes."""
	client.app.state.grocy_http_client = GrocyWithEquipment(grocy['client'])
	admin = session_api(client)
	admin.post('/admin/grocy-import', {'url': 'http://grocy.test', 'api_key': grocy['key']}, expect=202)
	job = wait_for(admin)
	assert job['state'] == 'done', job['error']
	first = rows(config.db_path, 'products')[0]
	twin = admin.post('/objects/products', {'name': first['name'], 'location_id': first['location_id'],
		'qu_id_purchase': first['qu_id_stock'], 'qu_id_stock': first['qu_id_stock']})['created_object_id']
	assert int(twin) != first['id']
	assert [p['id'] for p in rows(config.db_path, 'products') if p['name'] == first['name']] == [first['id'], int(twin)]


def test_import_makes_grocys_auto_add_the_households(grocy, client, config):
	"""grocy keeps "add products below their minimum to a shopping list" per user; the key owner's becomes the
	household's setting (services/auto_add.py), and isn't copied as a user setting."""
	source = grocy['api']
	settings = {**source.get('/user/settings'), 'shopping_list_auto_add_below_min_stock_amount': True,
		'shopping_list_auto_add_below_min_stock_amount_list_id': 1}
	client.app.state.grocy_http_client = GrocyWithEquipment(grocy['client'], answers={'/user/settings': settings})
	admin = session_api(client)
	admin.post('/admin/grocy-import', {'url': 'http://grocy.test', 'api_key': grocy['key']}, expect=202)
	job = wait_for(admin)
	assert job['state'] == 'done', job['error']
	assert session_api(client).get('/admin/me')['shopping_auto_add'] == {'enabled': True, 'list_id': 1}
	keys = {r['key'] for r in rows(config.db_path, 'user_settings')}
	assert not keys & {'shopping_list_auto_add_below_min_stock_amount', 'shopping_list_auto_add_below_min_stock_amount_list_id'}
