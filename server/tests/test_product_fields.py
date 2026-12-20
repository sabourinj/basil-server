"""basil-server's own product columns: brand, leftover and do_not_buy (migration 9003), and parent_product, bulk,
expiration_strategy and auto_print_label (migration 9009)."""

import json
import sqlite3

from basil_server.db import MIGRATIONS_DIR


def test_products_have_brand_and_flags(api, product):
	assert 'product_brand' in api.get('/system/info')['server']['features']
	assert 'product_flags' in api.get('/system/info')['server']['features']

	product = product['id']
	p = api.get(f'/objects/products/{product}')
	assert p['brand'] is None and p['leftover'] == 0 and p['do_not_buy'] == 0

	api.put(f'/objects/products/{product}', {'brand': 'Organic Meadow', 'do_not_buy': 1})
	p = api.get(f'/objects/products/{product}')
	assert (p['brand'], p['leftover'], p['do_not_buy']) == ('Organic Meadow', 0, 1)
	assert [x['id'] for x in api.get('/objects/products', params={'query[]': 'do_not_buy=1'})] == [product]

	loc = p['location_id']
	made = api.post('/objects/products', {'name': 'Chili', 'location_id': loc, 'qu_id_purchase': p['qu_id_stock'],
		'qu_id_stock': p['qu_id_stock'], 'leftover': 1})['created_object_id']
	assert api.get(f'/objects/products/{made}')['leftover'] == 1


def run_9003_updates(con):
	"""9003 after its ALTERs, which have already run on the test database."""
	sql = (MIGRATIONS_DIR / '9003.sql').read_text(encoding='utf-8')
	con.executescript(sql[sql.index('DROP TRIGGER'):])


def test_migration_copies_the_custom_fields(config, client):
	"""What 9003 does on a server whose apps kept these in custom fields: the values move over."""
	con = sqlite3.connect(config.db_path)
	try:
		loc = con.execute('SELECT id FROM locations LIMIT 1').fetchone()[0]
		qu = con.execute('SELECT id FROM quantity_units LIMIT 1').fetchone()[0]
		ids = []
		for name in ('Milk', 'Chili', 'Soda', 'Beans'):
			ids.append(con.execute('INSERT INTO products (name, location_id, qu_id_purchase, qu_id_stock) VALUES (?, ?, ?, ?)',
				[name, loc, qu, qu]).lastrowid)
		milk, chili, soda, beans = ids

		def field(name, caption, type_):
			return con.execute('INSERT INTO userfields (entity, name, caption, type) VALUES (?, ?, ?, ?)',
				['products', name, caption, type_]).lastrowid

		maker = field('maker', 'Brand', 'text-single-line')  # matched by its caption
		leftover = field('leftover', 'Leftover', 'checkbox')
		dnb = field('dnb', 'Do not buy', 'checkbox')
		field('brand', 'Brand', 'checkbox')  # wrong type: ignored
		for field_id, product_id, value in ((maker, milk, ' Organic Meadow '), (maker, beans, ''),
				(leftover, chili, '1'), (leftover, milk, '0'), (dnb, soda, 'true')):
			con.execute('INSERT INTO userfield_values (field_id, object_id, value) VALUES (?, ?, ?)',
				[field_id, str(product_id), value])

		run_9003_updates(con)
		rows = {r[0]: r[1:] for r in con.execute(
			f"SELECT id, brand, leftover, do_not_buy FROM products WHERE id IN ({','.join('?' * 4)})", ids)}
	finally:
		con.close()
	assert rows == {
		milk: ('Organic Meadow', 0, 0),
		chili: (None, 1, 0),
		soda: (None, 0, 1),
		beans: (None, 0, 0),
	}


def test_migration_survives_a_product_nested_two_levels(config, client):
	"""grocy checks nesting only on UPDATE, so a database can hold Pantry > Beans > Black beans. 9003 must
	still run, even when the middle product has a value to copy, and leave grocy's check in place."""
	con = sqlite3.connect(config.db_path)
	try:
		loc = con.execute('SELECT id FROM locations LIMIT 1').fetchone()[0]
		qu = con.execute('SELECT id FROM quantity_units LIMIT 1').fetchone()[0]

		def product(name, parent=None):
			return con.execute('INSERT INTO products (name, location_id, qu_id_purchase, qu_id_stock, parent_product_id) '
				'VALUES (?, ?, ?, ?, ?)', [name, loc, qu, qu, parent]).lastrowid

		top = product('Pantry')
		middle = product('Beans', top)
		bottom = product('Black beans', middle)
		brand = con.execute("INSERT INTO userfields (entity, name, caption, type) VALUES ('products', 'brand', 'Brand', "
			"'text-single-line')").lastrowid
		flag = con.execute("INSERT INTO userfields (entity, name, caption, type) VALUES ('products', 'do_not_buy', "
			"'Do not buy', 'checkbox')").lastrowid
		con.execute('INSERT INTO userfield_values (field_id, object_id, value) VALUES (?, ?, ?)', [brand, str(middle), 'Goya'])
		con.execute('INSERT INTO userfield_values (field_id, object_id, value) VALUES (?, ?, ?)', [flag, str(middle), '1'])
		con.commit()

		run_9003_updates(con)
		assert con.execute('SELECT brand, do_not_buy FROM products WHERE id = ?', [middle]).fetchone() == ('Goya', 1)
		assert con.execute('SELECT parent_product_id FROM products WHERE id = ?', [bottom]).fetchone() == (middle,)
		try:
			con.execute('UPDATE products SET name = name WHERE id = ?', [middle])
		except sqlite3.IntegrityError as ex:
			assert 'nesting level' in str(ex)
		else:
			raise AssertionError("grocy's nesting check is gone")
	finally:
		con.close()


# ------------------------------------------------------------------ migration 9009

def test_the_9009_columns(api, product):
	"""products.parent_product and .bulk, product_groups.expiration_strategy, product_barcodes.auto_print_label."""
	assert 'product_fields' in api.get('/system/info')['server']['features']
	product = product['id']
	p = api.get(f'/objects/products/{product}')
	assert (p['parent_product'], p['bulk']) == (0, 0)
	api.put(f'/objects/products/{product}', {'bulk': 1, 'parent_product': 1})
	assert [x['id'] for x in api.get('/objects/products', params={'query[]': 'bulk=1'})] == [product]

	group = api.post('/objects/product_groups', {'name': 'Dairy'})['created_object_id']
	assert api.get(f'/objects/product_groups/{group}')['expiration_strategy'] == 'ai_estimate'
	api.put(f'/objects/product_groups/{group}', {'expiration_strategy': 'user_entry'})
	assert api.get(f'/objects/product_groups/{group}')['expiration_strategy'] == 'user_entry'
	api.put(f'/objects/product_groups/{group}', {'expiration_strategy': 'guess'}, expect=400)

	barcode = api.post('/objects/product_barcodes', {'product_id': product, 'barcode': '123456'})['created_object_id']
	assert api.get(f'/objects/product_barcodes/{barcode}')['auto_print_label'] == 0
	api.put(f'/objects/product_barcodes/{barcode}', {'auto_print_label': 1})
	assert api.get(f'/objects/product_barcodes/{barcode}')['auto_print_label'] == 1


def run_9009_updates(con):
	"""9009 after its ALTERs, which have already run on the test database."""
	sql = (MIGRATIONS_DIR / '9009.sql').read_text(encoding='utf-8')
	con.executescript(sql[sql.index('DROP TRIGGER'):])


def test_migration_9009_copies_the_custom_fields(config, client):
	con = sqlite3.connect(config.db_path)
	try:
		loc = con.execute('SELECT id FROM locations LIMIT 1').fetchone()[0]
		qu = con.execute('SELECT id FROM quantity_units LIMIT 1').fetchone()[0]
		top = con.execute('INSERT INTO products (name, location_id, qu_id_purchase, qu_id_stock) VALUES (?, ?, ?, ?)',
			['Beans', loc, qu, qu]).lastrowid
		# Nested two levels, as grocy allows on INSERT: 9009 must still run
		middle = con.execute('INSERT INTO products (name, location_id, qu_id_purchase, qu_id_stock, parent_product_id) '
			'VALUES (?, ?, ?, ?, ?)', ['Black beans', loc, qu, qu, top]).lastrowid
		bottom = con.execute('INSERT INTO products (name, location_id, qu_id_purchase, qu_id_stock, parent_product_id) '
			'VALUES (?, ?, ?, ?, ?)', ['Canned black beans', loc, qu, qu, middle]).lastrowid
		rice = con.execute('INSERT INTO products (name, location_id, qu_id_purchase, qu_id_stock) VALUES (?, ?, ?, ?)',
			['Rice', loc, qu, qu]).lastrowid
		groups = [con.execute('INSERT INTO product_groups (name) VALUES (?)', [n]).lastrowid
			for n in ('Dairy', 'Canned', 'Spices', 'Other')]
		barcode = con.execute("INSERT INTO product_barcodes (product_id, barcode) VALUES (?, '555')", [rice]).lastrowid

		def field(entity, name, caption, type_='checkbox'):
			return con.execute('INSERT INTO userfields (entity, name, caption, type) VALUES (?, ?, ?, ?)',
				[entity, name, caption, type_]).lastrowid

		def value(field_id, object_id, v):
			con.execute('INSERT INTO userfield_values (field_id, object_id, value) VALUES (?, ?, ?)',
				[field_id, str(object_id), v])

		parent = field('products', 'parent_product', 'Parent Product')
		bulk_caption = field('products', 'big', 'Bulk')
		case_item = field('products', 'case_item', 'Case item')  # what a paired panel was set to use: wins
		strategy = field('product_groups', 'expiration_strategy', 'Expiration Strategy', 'preset-list')
		auto = field('product_barcodes', 'auto_print_label', 'Auto Print Label')
		value(parent, top, '1')
		value(parent, middle, '1')
		value(bulk_caption, top, '1')
		value(case_item, rice, 'on')
		for g, v in zip(groups, ('not_required', 'User Entry', 'whatever', '')):
			value(strategy, g, v)
		value(auto, barcode, '1')
		con.execute("INSERT INTO basil_devices (name, kind, user_id, settings) VALUES "
			"('Garage', 'bulk', 1, '{\"bulk_field\": \"case_item\", \"shopping_list_id\": 2}')")
		con.commit()

		run_9009_updates(con)
		products = {r[0]: r[1:] for r in con.execute('SELECT id, parent_product, bulk FROM products WHERE id IN (?, ?, ?, ?)',
			[top, middle, bottom, rice])}
		strategies = [r[0] for r in con.execute(
			f"SELECT expiration_strategy FROM product_groups WHERE id IN ({','.join('?' * 4)}) ORDER BY id", groups)]
		auto_print = con.execute('SELECT auto_print_label FROM product_barcodes WHERE id = ?', [barcode]).fetchone()[0]
		settings, version = con.execute("SELECT settings, config_version FROM basil_devices WHERE name = 'Garage'").fetchone()
		try:
			con.execute('UPDATE products SET name = name WHERE id = ?', [middle])
		except sqlite3.IntegrityError as ex:
			assert 'nesting level' in str(ex)
		else:
			raise AssertionError("grocy's nesting check is gone")
	finally:
		con.close()
	assert products == {top: (1, 0), middle: (1, 0), bottom: (0, 0), rice: (0, 1)}
	assert strategies == ['not_required', 'user_entry', 'ai_estimate', 'ai_estimate']
	assert auto_print == 1
	assert json.loads(settings) == {'shopping_list_id': 2} and version == 2
