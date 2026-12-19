"""The admin page and the routes behind it: sign-in, sessions, key reveal, passwords."""

import io
import json

import segno

from fastapi.testclient import TestClient

from basil_server.app import create_app

from conftest import Api


class SessionApi(Api):
	"""Signed in the way the admin page is: with a session token instead of an API key."""

	def __init__(self, client, token):
		super().__init__(client, None)
		self.token = token

	def _call(self, method, path, json=None, expect=None, **kw):
		kw.setdefault('headers', {})['BASIL-SESSION'] = self.token
		return super()._call(method, path, json=json, expect=expect, **kw)


def session_api(client, username='admin', password='admin') -> Api:
	res = client.post('/api/admin/login', json={'username': username, 'password': password})
	assert res.status_code == 200, res.text
	return SessionApi(client, res.json()['token'])


def test_page_is_served_to_browsers_and_json_to_clients(client):
	page = client.get('/', headers={'Accept': 'text/html,application/xhtml+xml'})
	assert page.status_code == 200
	assert page.headers['content-type'].startswith('text/html')
	assert 'Basil Server' in page.text
	# Relative API paths, so the page works under Home Assistant's ingress path
	assert "'api/' + path" in page.text and "'/api/" not in page.text

	assert client.get('/').json()['name'] == 'basil-server'
	logo = client.get('/logo.png')
	assert logo.status_code == 200 and logo.content[:4] == b'\x89PNG'
	for name in ('PlusJakartaSans.ttf', 'JetBrainsMono.ttf'):
		font = client.get(f'/assets/fonts/{name}')
		assert font.status_code == 200 and font.headers['content-type'] == 'font/ttf' and len(font.content) > 10000
	assert client.get('/assets/fonts/PlusJakartaSans-OFL.txt').status_code == 404
	assert client.get('/assets/fonts/..%2Fapp.py').status_code == 404


def test_login_and_session(client):
	assert client.post('/api/admin/login', json={'username': 'admin', 'password': 'nope'}).status_code == 401
	assert client.get('/api/admin/me').status_code == 401

	api = session_api(client)
	me = api.get('/admin/me')
	assert me['user']['username'] == 'admin'
	assert me['auth'] == 'session' and me['is_admin'] and me['default_password']
	assert 'password' not in me['user']
	# A session works on the rest of the API too
	assert api.get('/users')

	api.post('/admin/logout', expect=204)
	api.get('/admin/me', expect=401)


def test_initial_key_can_be_revealed(client, config):
	initial = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	api = session_api(client)
	keys = api.get('/admin/api-keys')
	assert len(keys) == 1 and keys[0]['description'] == 'Initial key'
	assert api.get(f"/admin/api-keys/{keys[0]['id']}/key")['api_key'] == initial


def test_keys_of_other_users_need_admin(api, client):
	api.post('/users', {'username': 'kim', 'password': 'kimkimkim'}, expect=204)
	kim_id = next(u['id'] for u in api.get('/users') if u['username'] == 'kim')
	api.put(f'/users/{kim_id}/permissions', {'permissions': []})
	admin_key = api.get('/admin/api-keys')[0]['id']

	kim = session_api(client, 'kim', 'kimkimkim')
	assert not kim.get('/admin/me')['is_admin']
	kim.get(f'/admin/api-keys/{admin_key}/key', expect=403)
	own = kim.post('/admin/api-keys', {'description': 'Kim phone'})
	assert kim.get(f"/admin/api-keys/{own['id']}/key")['api_key'] == own['api_key']
	assert [k['id'] for k in kim.get('/admin/api-keys')] == [own['id']]

	# Deleting a user removes their keys and sessions
	api.delete(f'/users/{kim_id}')
	kim.get('/admin/me', expect=401)
	assert all(k['user_id'] != kim_id for k in api.get('/admin/api-keys'))


def test_change_password(client):
	api = session_api(client)
	other = session_api(client)
	api.post('/admin/password', {'current_password': 'wrong', 'new_password': 'longenough'}, expect=400)
	api.post('/admin/password', {'current_password': 'admin', 'new_password': 'short'}, expect=400)
	api.post('/admin/password', {'current_password': 'admin', 'new_password': 'longenough'}, expect=204)

	assert not api.get('/admin/me')['default_password']  # this browser stays signed in
	other.get('/admin/me', expect=401)  # others are signed out
	assert client.post('/api/admin/login', json={'username': 'admin', 'password': 'admin'}).status_code == 401
	session_api(client, 'admin', 'longenough')


def test_cannot_delete_yourself(api):
	api.delete('/users/1', expect=400)


def test_home_assistant_ingress(config, monkeypatch):
	app = create_app(config)
	ingress = {'X-Ingress-Path': '/api/hassio_ingress/abc'}

	# Not running under Home Assistant: the header alone gets nobody in
	with TestClient(app, client=('172.30.32.2', 50000)) as c:
		assert c.get('/api/admin/me', headers=ingress).status_code == 401

	monkeypatch.setenv('SUPERVISOR_TOKEN', 'x')
	with TestClient(app, client=('172.30.32.2', 50000)) as c:
		me = c.get('/api/admin/me', headers=ingress).json()
		assert me['auth'] == 'ingress' and me['user']['id'] == 1
		assert me['home_assistant']['hostname']
		assert c.get('/api/admin/me').status_code == 401  # needs the ingress header too
	# ...and only from Home Assistant's proxy
	with TestClient(app, client=('192.168.1.50', 50000)) as c:
		assert c.get('/api/admin/me', headers=ingress).status_code == 401


def test_key_qr_code(client, config):
	import io

	import segno

	initial = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	api = session_api(client)
	key_id = api.get('/admin/api-keys')[0]['id']

	res = api._call('GET', f'/admin/api-keys/{key_id}/qr', params={'url': 'http://192.168.1.35:9283/'}, expect=200)
	assert res.headers['content-type'].startswith('image/svg+xml')
	# grocy's format, which the Basil app parses: <server>/api|<key>
	expected = io.BytesIO()
	segno.make(f'http://192.168.1.35:9283/api|{initial}', error='m').save(expected, kind='svg', scale=6, border=4,
		dark='#000', light='#fff', xmldecl=False, svgns=True)
	assert res.content == expected.getvalue()

	for bad in ('', 'ftp://x', 'http://a|b', 'http://a b'):
		api._call('GET', f'/admin/api-keys/{key_id}/qr', params={'url': bad}, expect=400)
	api._call('GET', '/admin/api-keys/999/qr', params={'url': 'http://x'}, expect=404)


def test_me_reports_a_lan_address(client):
	me = session_api(client).get('/admin/me')
	assert 'lan_address' in me


def test_public_address_setting(client, config):
	initial = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	api = session_api(client)
	key_id = api.get('/admin/api-keys')[0]['id']
	assert api.get('/admin/me')['public_url'] is None
	# Without an address and with no public address saved, there's nothing to put in the QR code
	api._call('GET', f'/admin/api-keys/{key_id}/qr', expect=400)

	api.put('/admin/settings', {'public_url': ' https://basil.example.org/api/ '})
	assert api.get('/admin/me')['public_url'] == 'https://basil.example.org'
	assert json.loads((config.data_dir / 'basil-settings.json').read_text()) == {'public_url': 'https://basil.example.org'}

	# The QR code falls back to it
	qr = api._call('GET', f'/admin/api-keys/{key_id}/qr', expect=200).content
	expected = io.BytesIO()
	segno.make(f'https://basil.example.org/api|{initial}', error='m').save(expected, kind='svg', scale=6, border=4,
		dark='#000', light='#fff', xmldecl=False, svgns=True)
	assert qr == expected.getvalue()

	for bad in ('basil.example.org', 'https://', 'https://a b', 'ftp://x'):
		api.put('/admin/settings', {'public_url': bad}, expect=400)
	assert api.get('/admin/me')['public_url'] == 'https://basil.example.org'

	# Only admins change it
	api.post('/users', {'username': 'kim', 'password': 'kimkimkim'}, expect=204)
	kim_id = next(u['id'] for u in api.get('/users') if u['username'] == 'kim')
	api.put(f'/users/{kim_id}/permissions', {'permissions': []})
	kim = session_api(client, 'kim', 'kimkimkim')
	kim.put('/admin/settings', {'public_url': 'https://evil.example'}, expect=403)
	assert kim.get('/admin/me')['public_url'] == 'https://basil.example.org'

	api.put('/admin/settings', {'public_url': ''})
	assert api.get('/admin/me')['public_url'] is None


def test_database_metrics(client, config):
	admin = session_api(client)
	milk = admin.post('/objects/products', {'name': 'Milk', 'location_id': 1, 'qu_id_purchase': 1, 'qu_id_stock': 1})
	assert milk['created_object_id']
	(config.storage_path / 'productpictures').mkdir(parents=True, exist_ok=True)
	(config.storage_path / 'productpictures' / 'milk.png').write_bytes(b'x' * 1000)
	backup = config.data_dir / 'backups' / 'before-grocy-import-20261219-000000'
	backup.mkdir(parents=True)
	(backup / 'grocy.db').write_bytes(b'y' * 500)

	m = admin.get('/admin/database')
	assert m['database']['size'] >= config.db_path.stat().st_size > 0
	assert m['database']['latest_migration'] and m['database']['sqlite_version']
	assert m['tables']['products'] == 1 and m['tables']['users'] == 1 and m['tables']['api_keys'] >= 1
	assert m['storage']['groups']['productpictures'] == {'size': 1000, 'files': 1}
	assert m['storage']['files'] == 1
	assert m['backups'][0]['name'] == backup.name and m['backups'][0]['size'] == 500
	assert m['disk']['free'] > 0

	# Admins only
	admin.post('/users', {'username': 'lee', 'password': 'leeleelee'}, expect=204)
	lee_id = next(u['id'] for u in admin.get('/users') if u['username'] == 'lee')
	admin.put(f'/users/{lee_id}/permissions', {'permissions': []})
	session_api(client, 'lee', 'leeleelee').get('/admin/database', expect=403)
