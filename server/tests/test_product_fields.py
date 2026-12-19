"""basil-server's own product columns (migration 9003): brand, leftover and do_not_buy."""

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

		# 9003's UPDATEs (its ALTERs have already run)
		sql = (MIGRATIONS_DIR / '9003.sql').read_text(encoding='utf-8')
		con.executescript(sql[sql.index('UPDATE products'):])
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
