"""Pairing Basil Bulk's touch panels (kind 'bulk', migration 9007, services/devices.py)."""

import sqlite3

import pytest

from basil_server.db import Database, migrate
from basil_server.services import devices
from conftest import Api
from test_devices import pair


@pytest.fixture(autouse=True)
def no_codes():
	devices.cancel_codes()
	yield
	devices.cancel_codes()


@pytest.fixture
def admin(client):
	from test_web import session_api
	return session_api(client)


def test_a_bulk_pairs_without_topics_or_the_broker(client, admin):
	admin.put('/admin/mqtt', {'host': 'broker.lan', 'port': 1883, 'username': 'basil', 'password': 'secret'})
	paired = pair(client, admin, kind='bulk', name='Garage Bulk', hostname='basil-bulk-reterminal',
		hardware_id='aa:bb:cc:dd:ee:ff', version='2026.12.19')
	assert paired['api_key']
	assert paired['device']['kind'] == 'bulk' and paired['device']['name'] == 'Garage Bulk'
	assert paired['mqtt'] is None  # the broker's password never reaches a panel
	assert paired['settings'] == {'shopping_list_id': 1}  # which products: products.bulk (migration 9009)
	# The key reads the pantry like any grocy client
	panel = Api(client, paired['api_key'])
	assert isinstance(panel.get('/objects/products'), list)
	assert panel.get('/basil/devices/me/config')['mqtt'] is None
	listed = admin.get('/admin/devices')[0]
	assert listed['kind'] == 'bulk' and listed['topic_prefix'] is None


def test_no_kind_still_pairs_a_capture(client, admin):
	paired = pair(client, admin, hostname='pantry')
	assert paired['device']['kind'] == 'capture'
	assert admin.get('/admin/devices')[0]['topic_prefix'] == 'basil/capture'


def test_a_bulk_does_not_take_the_first_captures_prefix(client, admin):
	pair(client, admin, kind='bulk')
	pair(client, admin, hostname='pantry')
	assert [d['topic_prefix'] for d in admin.get('/admin/devices')] == [None, 'basil/capture']


def test_an_unknown_kind_is_refused_and_keeps_the_code(client, admin):
	code = admin.post('/admin/devices/pairing-code', {'url': 'http://192.168.1.10:9283'})['code']
	res = client.post('/api/basil/devices/pair', json={'code': code, 'kind': 'toaster'})
	assert res.status_code == 400
	res = client.post('/api/basil/devices/pair', json={'code': code, 'kind': 'bulk'})
	assert res.status_code == 200, res.text


def test_bulk_settings(client, admin):
	paired = pair(client, admin, kind='bulk')
	panel = Api(client, paired['api_key'])
	device_id = paired['device']['id']
	admin.put(f'/admin/devices/{device_id}', {'settings': {'shopping_list_id': 2}}, expect=200)
	config = panel.get('/basil/devices/me/config')
	assert config['config_version'] == 2
	assert config['settings'] == {'shopping_list_id': 2}
	# bulk_field is gone: a panel reads products.bulk (migration 9009)
	for bad in ({'bulk_field': 'bulk'}, {'shopping_list_id': 0}, {'consume_amount': 2}, {'beeps': {}}):
		admin.put(f'/admin/devices/{device_id}', {'settings': bad}, expect=400)
	admin.put(f'/admin/devices/{device_id}', {'topic_prefix': 'basil/bulk'}, expect=400)


def test_a_capture_refuses_bulk_settings(client, admin):
	paired = pair(client, admin)
	# Bulk has no setting of its own besides the list, which a Capture has too; bulk_field is gone everywhere
	admin.put(f"/admin/devices/{paired['device']['id']}", {'settings': {'bulk_field': 'bulk'}}, expect=400)


def test_broker_changes_leave_bulks_alone(client, admin):
	bulk = Api(client, pair(client, admin, kind='bulk')['api_key'])
	capture = Api(client, pair(client, admin)['api_key'])
	admin.put('/admin/mqtt', {'host': 'broker.lan'})
	assert capture.post('/basil/devices/me/heartbeat', {})['config_version'] == 2
	assert bulk.post('/basil/devices/me/heartbeat', {})['config_version'] == 1


def test_a_bulk_heartbeat(client, admin):
	panel = Api(client, pair(client, admin, kind='bulk')['api_key'])
	panel.post('/basil/devices/me/heartbeat', {'version': '2026.12.19 10:00:00', 'uptime_sec': 120,
		'item_count': 7, 'sync_age_sec': 60, 'last_result': ''})
	listed = admin.get('/admin/devices')[0]
	assert listed['online'] and listed['version'] == '2026.12.19 10:00:00'
	assert listed['status'] == {'uptime_sec': 120, 'item_count': 7, 'sync_age_sec': 60,
		'last_result': ''}


def test_removing_a_bulk_revokes_its_key(client, admin):
	paired = pair(client, admin, kind='bulk')
	admin.delete(f"/admin/devices/{paired['device']['id']}", expect=204)
	res = client.get('/api/objects/products', headers={'GROCY-API-KEY': paired['api_key']})
	assert res.status_code == 401


def test_migration_9007_keeps_existing_captures(config, client, admin):
	"""A database from 0.2.x, with a Capture paired, comes through the rebuild unchanged."""
	paired = pair(client, admin, hostname='pantry')
	before = admin.get('/admin/devices')
	db = Database(config.db_path)
	try:
		assert db.scalar('SELECT COUNT(*) FROM migrations WHERE migration = 9007') == 1
		# Put the table back as 9004 made it, and forget 9007 ran
		db.executescript('''BEGIN;
			CREATE TABLE old AS SELECT * FROM basil_devices;
			DROP TABLE basil_devices;
			CREATE TABLE basil_devices (
				id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE, name TEXT NOT NULL,
				kind TEXT NOT NULL CHECK(kind IN ('capture')), api_key_id INTEGER, user_id INTEGER NOT NULL,
				topic_prefix TEXT NOT NULL UNIQUE, settings TEXT NOT NULL DEFAULT '{}',
				config_version INTEGER NOT NULL DEFAULT 1, hardware_id TEXT, hostname TEXT, version TEXT,
				status TEXT, last_seen DATETIME,
				row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime')));
			INSERT INTO basil_devices SELECT * FROM old;
			DROP TABLE old;
			DELETE FROM migrations WHERE migration = 9007;
			COMMIT;''')
		with pytest.raises(sqlite3.IntegrityError):
			db.execute("INSERT INTO basil_devices (name, kind, user_id, topic_prefix) VALUES ('x', 'bulk', 1, 'x')")
	finally:
		db.close()
	assert migrate(config) == 1
	assert admin.get('/admin/devices') == before
	assert Api(client, paired['api_key']).get('/basil/devices/me/config')['device']['kind'] == 'capture'
	pair(client, admin, kind='bulk')
	assert [d['kind'] for d in admin.get('/admin/devices')] == ['capture', 'bulk']
