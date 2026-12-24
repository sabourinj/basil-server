"""Migration 9037: products may share a name, such as two brands' "Black Cherry Yogurt", which their barcodes
tell apart. grocy keeps products.name UNIQUE; basil-server says so in its features."""

import sqlite3

from basil_server import db as db_module
from basil_server.config import Config
from basil_server.db import migrate


def product(api, name, **fields):
	body = {'name': name, 'location_id': 1, 'qu_id_purchase': 1, 'qu_id_stock': 1, **fields}
	return int(api.post('/objects/products', body)['created_object_id'])


def test_two_products_can_share_a_name(api):
	assert 'duplicate_names' in api.get('/system/info')['server']['features']
	activia = product(api, 'Black Cherry Yogurt', brand='Activia')
	fermiere = product(api, 'Black Cherry Yogurt', brand='La Fermière')
	assert activia != fermiere
	api.post('/objects/product_barcodes', {'product_id': activia, 'barcode': '036632031423'})
	api.post('/objects/product_barcodes', {'product_id': fermiere, 'barcode': '842605119967'})
	assert api.get('/stock/products/by-barcode/842605119967')['product']['id'] == fermiere
	assert api.get('/stock/products/by-barcode/036632031423')['product']['id'] == activia
	# The table's triggers came through: stock is added, and deleting a product takes its barcodes
	api.post(f'/stock/products/{fermiere}/add', {'amount': 2})
	assert api.get(f'/stock/products/{fermiere}')['stock_amount'] == 2
	api.delete(f'/objects/products/{activia}')
	assert api.get(f'/objects/product_barcodes?query[]=product_id={activia}') == []


def test_migration_9037_keeps_products_ids_and_triggers(tmp_path, monkeypatch):
	"""An existing database, migrated before 9037: its products keep their ids, barcodes, triggers and next id."""
	config = Config(tmp_path / 'data')
	monkeypatch.setattr(db_module, 'PHP_MIGRATIONS', db_module.PHP_MIGRATIONS - {9037})
	migrate(config)
	monkeypatch.undo()
	con = sqlite3.connect(config.db_path)
	triggers_before = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'products'")}
	add = "INSERT INTO products (id, name, location_id, qu_id_purchase, qu_id_stock) VALUES (?, ?, 1, 1, 1)"
	con.execute(add, [7, 'Black Cherry Yogurt'])
	con.execute(add, [9, 'Oat Milk'])
	con.execute('DELETE FROM products WHERE id = 9')
	con.execute("INSERT INTO product_barcodes (product_id, barcode) VALUES (7, '036632031423')")
	con.commit()
	try:
		con.execute(add, [None, 'Black Cherry Yogurt'])
		raise AssertionError('names were unique before 9037')
	except sqlite3.IntegrityError:
		pass
	con.close()

	assert migrate(config) == 1
	con = sqlite3.connect(config.db_path)
	try:
		con.execute(add, [None, 'Black Cherry Yogurt'])
		ids = [r[0] for r in con.execute("SELECT id FROM products WHERE name = 'Black Cherry Yogurt' ORDER BY id")]
		assert ids == [7, 10]  # 9 was used once, so the next is 10
		assert con.execute("SELECT barcode FROM product_barcodes WHERE product_id = 7").fetchone()[0] == '036632031423'
		assert con.execute('SELECT COUNT(*) FROM stock_current').fetchone() is not None  # views read the new table
		triggers_after = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND tbl_name = 'products'")}
		assert triggers_after == triggers_before and triggers_before
		con.execute('DELETE FROM products WHERE id = 7')
		assert con.execute('SELECT COUNT(*) FROM product_barcodes WHERE product_id = 7').fetchone()[0] == 0  # trigger
		assert con.execute('SELECT COUNT(*) FROM basil_removed_products WHERE id = 7').fetchone()[0] == 1  # 9036's trigger
		names = {r[0] for r in con.execute('SELECT name FROM sqlite_master')}
		assert 'products_9037_old' not in names
	finally:
		con.close()
