"""Pairing Basil Capture devices, their settings and heartbeats, and the MQTT broker they get
(migration 9004, services/devices.py and services/mqtt.py)."""

import os
import socket
import struct
import threading
import time

import pytest

from basil_server.db import Database
from basil_server.services import devices, mqtt
from conftest import Api
from test_web import session_api

URL = 'http://192.168.1.10:9283'


@pytest.fixture(autouse=True)
def no_codes():
	devices.cancel_codes()
	yield
	devices.cancel_codes()


@pytest.fixture
def admin(client):
	return session_api(client)


@pytest.fixture
def broker():
	"""A fake MQTT broker that accepts user basil / password right, and refuses anyone else."""
	server = socket.socket()
	server.bind(('127.0.0.1', 0))
	server.listen()
	seen = []

	def serve():
		while True:
			try:
				conn, _ = server.accept()
			except OSError:
				return
			with conn:
				data = conn.recv(1024)
				seen.append(data)
				ok = b'basil' in data and b'right' in data
				conn.sendall(bytes([0x20, 2, 0, 0 if ok else 4]))
				conn.recv(16)

	threading.Thread(target=serve, daemon=True).start()
	yield {'port': server.getsockname()[1], 'seen': seen}
	server.close()


def pair(client, admin, **body):
	code = admin.post('/admin/devices/pairing-code', {'url': URL})
	res = client.post('/api/basil/devices/pair', json={'code': code['code'], **body})
	assert res.status_code == 200, res.text
	return res.json()


def test_pairing_code_and_its_qr(admin):
	code = admin.post('/admin/devices/pairing-code', {'url': URL + '/api'})
	assert len(code['code']) == 8 and code['expires_in'] == 600
	assert code['payload'] == f"basilpair:{URL}/{code['code']}"
	assert code['qr_svg'].startswith('<svg')


def test_a_code_without_an_address_needs_the_public_one(admin, config):
	admin.post('/admin/devices/pairing-code', {}, expect=400)
	config.save_server_settings({'public_url': 'https://basil.example.org'})
	assert admin.post('/admin/devices/pairing-code', {})['payload'].startswith('basilpair:https://basil.example.org/')


def test_pairing_makes_a_device_with_its_own_key(client, admin, api):
	paired = pair(client, admin, hostname='pantry-pi', hardware_id='b8:27:eb:00:00:01', version='1.2')
	assert paired['device']['name'] == 'pantry-pi' and paired['device']['kind'] == 'capture'
	assert paired['user']['username'] == 'admin'
	assert paired['settings']['consume_amount'] == 1 and paired['settings']['spoil_on_consume'] is False
	assert paired['mqtt'] is None  # no broker set yet

	# The key works on grocy's API like any other
	device = Api(client, paired['api_key'])
	assert device.get('/system/info')['server']['name'] == 'basil-server'
	assert device.get('/basil/devices/me/config')['device']['id'] == paired['device']['id']

	listed = admin.get('/admin/devices')
	assert [d['name'] for d in listed] == ['pantry-pi']
	assert listed[0]['online'] is True and listed[0]['version'] == '1.2' and listed[0]['topic_prefix'] == 'basil/capture'
	assert any(k['description'] == 'Device: pantry-pi' for k in admin.get('/admin/api-keys'))


def test_a_code_works_once(client, admin):
	code = admin.post('/admin/devices/pairing-code', {'url': URL})['code']
	assert client.post('/api/basil/devices/pair', json={'code': code}).status_code == 200
	assert client.post('/api/basil/devices/pair', json={'code': code}).status_code == 403


def test_a_code_as_typed_by_hand(client, admin):
	code = admin.post('/admin/devices/pairing-code', {'url': URL})['code']
	typed = (code[:4] + '-' + code[4:]).lower().replace('0', 'o').replace('1', 'l')
	assert client.post('/api/basil/devices/pair', json={'code': typed}).status_code == 200


def test_an_expired_code_is_refused(client, admin, monkeypatch):
	code = admin.post('/admin/devices/pairing-code', {'url': URL})['code']
	now = devices.time.time()
	monkeypatch.setattr(devices.time, 'time', lambda: now + devices.CODE_TTL + 1)
	assert client.post('/api/basil/devices/pair', json={'code': code}).status_code == 403


def test_guessing_codes_is_slowed_down(client, admin):
	for _ in range(devices.MAX_FAILED_PAIRS):
		assert client.post('/api/basil/devices/pair', json={'code': 'WRONG000'}).status_code == 403
	code = admin.post('/admin/devices/pairing-code', {'url': URL})['code']
	assert client.post('/api/basil/devices/pair', json={'code': code}).status_code == 429


def test_only_an_admin_manages_devices(client, api, admin):
	api.post('/users', {'username': 'kid', 'password': 'kidkidkid'}, expect=204)
	user_id = next(u['id'] for u in api.get('/users') if u['username'] == 'kid')
	api.put(f'/users/{user_id}/permissions', {'permissions': []})
	kid = session_api(client, 'kid', 'kidkidkid')
	device_id = pair(client, admin)['device']['id']
	kid.post('/admin/devices/pairing-code', {'url': URL}, expect=403)
	kid.get('/admin/devices', expect=403)
	kid.put(f'/admin/devices/{device_id}', {'name': 'mine'}, expect=403)
	kid.delete(f'/admin/devices/{device_id}', expect=403)
	kid.get('/admin/mqtt', expect=403)
	kid.put('/admin/mqtt', {'host': '10.0.0.1'}, expect=403)


def test_only_a_device_key_has_a_device_config(api):
	api.get('/basil/devices/me/config', expect=404)
	api.post('/basil/devices/me/heartbeat', {}, expect=404)


def test_topic_prefixes(client, admin):
	first = pair(client, admin, hostname='pantry')
	second = pair(client, admin, hostname='Fridge Pi')
	third = pair(client, admin, hostname='Fridge Pi')
	prefixes = [d['topic_prefix'] for d in admin.get('/admin/devices')]
	assert prefixes == ['basil/capture', 'basil/fridge-pi', 'basil/fridge-pi-2']

	admin.put(f"/admin/devices/{third['device']['id']}", {'topic_prefix': 'basil/fridge-pi'}, expect=400)
	for bad in ('basil/#', 'basil/+/x', '/basil', 'basil/', 'basil//x', ''):
		admin.put(f"/admin/devices/{third['device']['id']}", {'topic_prefix': bad}, expect=400)
	admin.put(f"/admin/devices/{third['device']['id']}", {'topic_prefix': 'basil/garage'}, expect=200)
	assert Api(client, third['api_key']).get('/basil/devices/me/config')['config_version'] == 2
	assert first and second


def test_settings_changes_reach_the_device(client, admin, api):
	paired = pair(client, admin)
	device = Api(client, paired['api_key'])
	device_id = paired['device']['id']
	assert device.post('/basil/devices/me/heartbeat', {})['config_version'] == 1

	admin.put(f'/admin/devices/{device_id}', {'name': 'Pantry', 'settings': {
		'consume_amount': 2, 'spoil_on_consume': True, 'beeps': {'success': 'low_high', 'error': None}}}, expect=200)
	assert device.post('/basil/devices/me/heartbeat', {})['config_version'] == 2
	config = device.get('/basil/devices/me/config')
	assert config['device']['name'] == 'Pantry'
	assert config['settings']['consume_amount'] == 2 and config['settings']['spoil_on_consume'] is True
	assert config['settings']['beeps'] == {'success': 'low_high', 'error': None}
	assert config['settings']['result_display_sec'] == 5  # the rest keep their defaults

	for bad in ({'consume_amount': 0}, {'spoil_on_consume': 'yes'}, {'shopping_list_id': 1.5},
			{'beeps': {'boom': 'x'}}, {'web_admin_token': 'x'}):
		admin.put(f'/admin/devices/{device_id}', {'settings': bad}, expect=400)


def test_a_device_can_act_as_another_user(client, admin, api):
	api.post('/users', {'username': 'pantry', 'password': 'pantrypantry'}, expect=204)
	user_id = next(u['id'] for u in api.get('/users') if u['username'] == 'pantry')
	paired = pair(client, admin)
	admin.put(f"/admin/devices/{paired['device']['id']}", {'user_id': user_id}, expect=200)
	device = Api(client, paired['api_key'])
	assert device.get('/basil/devices/me/config')['user']['username'] == 'pantry'
	assert device.get('/user')[0]['username'] == 'pantry'
	admin.put(f"/admin/devices/{paired['device']['id']}", {'user_id': 999}, expect=400)


def test_heartbeat_is_recorded_without_touching_the_change_time(client, admin, config):
	paired = pair(client, admin)
	device = Api(client, paired['api_key'])
	device.get('/basil/devices/me/config')  # Its key's first use, recorded
	# An hour back, so a heartbeat that moved the change time can't hide in the same second
	os.utime(config.db_path, (time.time(), time.time() - 3600))
	before = device.get('/system/db-changed-time')
	device.post('/basil/devices/me/heartbeat', {'version': '1.3', 'scanner_connected': True, 'queue_depth': 2,
		'last_scan': '2026-12-19 10:00:00', 'last_result': 'success', 'junk': {'x': 1}})
	assert device.get('/system/db-changed-time') == before
	listed = admin.get('/admin/devices')[0]
	assert listed['version'] == '1.3'
	assert listed['status'] == {'scanner_connected': True, 'queue_depth': 2, 'last_scan': '2026-12-19 10:00:00',
		'last_result': 'success'}


def test_restoring_the_change_time_inside_a_transaction_waits_for_the_commit(config):
	db = Database(config.db_path)
	try:
		os.utime(config.db_path, (time.time(), time.time() - 3600))
		before = db.changed_time()
		with db.transaction():
			db.execute("CREATE TABLE change_time_probe (x)")
			db.restore_changed_time(before)
		assert db.changed_time() == before
	finally:
		db.close()


def test_a_heartbeat_tells_the_admin_page_where_the_device_s_page_is(client, admin):
	paired = pair(client, admin)
	device = Api(client, paired['api_key'])
	device.post('/basil/devices/me/heartbeat', {'admin_url': 'http://192.168.1.40:8088/'})
	assert admin.get('/admin/devices')[0]['status'] == {'admin_url': 'http://192.168.1.40:8088/'}
	device.post('/basil/devices/me/heartbeat', {'admin_url': 'javascript:alert(1)'})
	assert admin.get('/admin/devices')[0]['status'] == {}


def test_removing_a_device_revokes_its_key(client, admin):
	paired = pair(client, admin)
	other = pair(client, admin)
	admin.delete(f"/admin/devices/{paired['device']['id']}")
	assert client.get('/api/basil/devices/me/config', headers={'GROCY-API-KEY': paired['api_key']}).status_code == 401
	assert Api(client, other['api_key']).get('/basil/devices/me/config')['device']['id'] == other['device']['id']
	admin.delete(f"/admin/devices/{paired['device']['id']}", expect=404)


def test_broker_settings_never_show_the_password(client, admin):
	assert admin.get('/admin/mqtt') == {'broker': None}
	admin.put('/admin/mqtt', {'host': '192.168.1.10', 'username': 'basil', 'password': 'secret'})
	assert admin.get('/admin/mqtt')['broker'] == {'host': '192.168.1.10', 'port': 1883, 'username': 'basil',
		'tls': False, 'password_set': True}
	# Left out, the password stays; sent empty, it goes
	admin.put('/admin/mqtt', {'host': '192.168.1.11', 'username': 'basil', 'tls': True})
	assert admin.get('/admin/mqtt')['broker']['password_set'] is True
	assert admin.get('/admin/mqtt')['broker']['port'] == 8883
	admin.put('/admin/mqtt', {'host': '192.168.1.11', 'password': ''})
	assert admin.get('/admin/mqtt')['broker']['password_set'] is False
	for bad in ({'host': 'mqtt://x'}, {'host': 'x', 'port': 70000}, {'host': 'x', 'tls': 'yes'}):
		admin.put('/admin/mqtt', bad, expect=400)
	admin.put('/admin/mqtt', {'host': ''})
	assert admin.get('/admin/mqtt') == {'broker': None}


def test_devices_get_the_broker_and_refetch_when_it_changes(client, admin):
	paired = pair(client, admin)
	device = Api(client, paired['api_key'])
	admin.put('/admin/mqtt', {'host': '192.168.1.10', 'username': 'basil', 'password': 'secret'})
	assert device.post('/basil/devices/me/heartbeat', {})['config_version'] == 2
	assert device.get('/basil/devices/me/config')['mqtt'] == {'host': '192.168.1.10', 'port': 1883,
		'username': 'basil', 'password': 'secret', 'tls': False, 'topic_prefix': 'basil/capture',
		'client_id': f"basil-capture-{paired['device']['id']}"}


def test_broker_test(admin, broker):
	admin.post('/admin/mqtt/test', {}, expect=400)  # nothing set
	result = admin.post('/admin/mqtt/test', {'host': '127.0.0.1', 'port': broker['port'], 'username': 'basil',
		'password': 'right'})
	assert result['ok'] is True
	assert b'MQTT' in broker['seen'][0] and b'basil-server-test' in broker['seen'][0]
	res = admin.post('/admin/mqtt/test', {'host': '127.0.0.1', 'port': broker['port'], 'username': 'basil',
		'password': 'wrong'}, expect=400)
	assert 'username or password' in res['error_message']

	# The saved settings, with the saved password
	admin.put('/admin/mqtt', {'host': '127.0.0.1', 'port': broker['port'], 'username': 'basil', 'password': 'right'})
	assert admin.post('/admin/mqtt/test', {})['ok'] is True
	assert admin.post('/admin/mqtt/test', {'host': '127.0.0.1', 'port': broker['port'], 'username': 'basil'})['ok']


def test_broker_test_reports_an_unreachable_broker(admin):
	with socket.socket() as s:
		s.bind(('127.0.0.1', 0))
		port = s.getsockname()[1]  # nothing listens here once it closes
	res = admin.post('/admin/mqtt/test', {'host': '127.0.0.1', 'port': port}, expect=400)
	assert "Couldn't reach" in res['error_message']


def test_connect_packet_lengths():
	packet = mqtt.connect_packet('c' * 200, 'u', 'p')
	# Remaining length over 127 takes two bytes
	length = (packet[1] & 0x7f) + (packet[2] << 7)
	assert packet[0] == 0x10 and packet[1] & 0x80 and length == len(packet) - 3
	assert struct.unpack('!H', packet[3:5]) == (4,)


def test_the_feature_is_listed(api):
	assert 'device_pairing' in api.get('/system/info')['server']['features']


def test_migration_makes_an_empty_table(config, client):
	db = Database(config.db_path)
	try:
		assert db.scalar('SELECT COUNT(*) FROM basil_devices') == 0
		assert db.scalar('SELECT COUNT(*) FROM migrations WHERE migration = 9004') == 1
	finally:
		db.close()
