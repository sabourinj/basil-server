"""The server's Gemini key: kept on the server, passed on to Google for allowed users only."""

import json

import httpx
import pytest

from test_web import session_api

KEY = 'AIzaSyTestKey-0123456789abcdefghij'
GENERATE = '/basil/gemini/v1beta/models/gemini-flash-latest:generateContent'


@pytest.fixture
def google(client):
	"""A fake generativelanguage.googleapis.com that records what reaches it."""
	seen = []

	def handle(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		if request.url.path == '/v1beta/models/broken:generateContent':
			return httpx.Response(400, json={'error': {'code': 400, 'message': 'Bad model', 'status': 'INVALID_ARGUMENT'}})
		if request.url.path == '/v1beta/models/offline:generateContent':
			raise httpx.ConnectError('no route')
		if request.method == 'GET':
			return httpx.Response(200, json={'models': [{'name': 'models/gemini-flash-latest'}]})
		return httpx.Response(200, json={'candidates': [{'content': {'parts': [{'text': 'Milk'}]}}]})

	client.app.state.gemini_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	return seen


def features(api):
	return api.get('/system/info')['server']['features']


def add_user(api, client, name):
	api.post('/users', {'username': name, 'password': name * 3}, expect=204)
	user_id = next(u['id'] for u in api.get('/users') if u['username'] == name)
	api.put(f'/users/{user_id}/permissions', {'permissions': []})
	return user_id, session_api(client, name, name * 3)


def test_without_a_key_nothing_is_offered(api, google):
	assert 'gemini' not in features(api)
	res = api._call('POST', GENERATE, json={'contents': []}, expect=404)
	assert res.json()['error']['status'] == 'NOT_FOUND'
	assert google == []


def test_admin_sets_the_key_and_clients_never_see_it(api, client, config, google):
	admin = session_api(client)
	for bad in ('short', 'has spaces in it 0123456789', 'x' * 201):
		admin.put('/admin/settings', {'gemini_api_key': bad}, expect=400)
	admin.put('/admin/settings', {'gemini_api_key': f' {KEY} '})

	status = admin.get('/admin/gemini')
	assert status['configured'] and status['source'] == 'settings' and status['hint'] == '…ghij'
	assert json.loads((config.data_dir / 'basil-settings.json').read_text())['gemini_api_key'] == KEY
	assert 'gemini' in features(api)
	for path in ('/system/info', '/admin/me', '/admin/gemini', '/users'):
		assert KEY not in json.dumps(admin.get(path)), path

	# Saving the public address alone leaves the key alone
	admin.put('/admin/settings', {'public_url': 'https://basil.example.org'})
	assert admin.get('/admin/gemini')['configured']

	admin.put('/admin/settings', {'gemini_api_key': ''})
	assert not admin.get('/admin/gemini')['configured']
	assert 'gemini' not in features(api)


def test_requests_reach_google_with_the_servers_key(api, config, google):
	config.save_server_settings({'gemini_api_key': KEY})
	body = {'contents': [{'parts': [{'text': 'Name this product'}]}]}

	reply = api.post(GENERATE + '?key=stolen&alt=sse', body)
	assert reply['candidates'][0]['content']['parts'][0]['text'] == 'Milk'
	sent = google[-1]
	assert sent.method == 'POST'
	assert str(sent.url) == 'https://generativelanguage.googleapis.com/v1beta/models/gemini-flash-latest:generateContent'
	assert sent.headers['x-goog-api-key'] == KEY
	assert json.loads(sent.content) == body

	models = api.get('/basil/gemini/v1beta/models?pageSize=1000')
	assert models['models'][0]['name'] == 'models/gemini-flash-latest'
	assert google[-1].url.params['pageSize'] == '1000'

	# Google's own errors come back as they are
	res = api._call('POST', '/basil/gemini/v1beta/models/broken:generateContent', json=body, expect=400)
	assert res.json()['error']['message'] == 'Bad model'

	res = api._call('POST', '/basil/gemini/v1beta/models/offline:generateContent', json=body, expect=502)
	assert res.json()['error']['status'] == 'UNAVAILABLE'


def test_only_basils_calls_are_passed_on(api, config, google):
	config.save_server_settings({'gemini_api_key': KEY})
	for method, path in (
		('POST', '/basil/gemini/v1beta/models/gemini-flash-latest:streamGenerateContent'),
		('POST', '/basil/gemini/v1beta/files'),
		('GET', '/basil/gemini/v1beta/models/gemini-flash-latest'),
		('POST', '/basil/gemini/v1beta/models/../../v1/tunedModels:generateContent'),
		('GET', '/basil/gemini/v1/models'),
	):
		res = api._call(method, path, json={}, expect=None)
		assert res.status_code == 404, (method, path, res.status_code)
	assert google == []


def test_admins_choose_who_may_use_it(api, client, config, google):
	config.save_server_settings({'gemini_api_key': KEY})
	admin = session_api(client)
	kim_id, kim = add_user(api, client, 'kim')

	assert kim_id in admin.get('/admin/gemini')['allowed_user_ids']  # allowed until an admin says otherwise
	assert 'gemini' in features(kim)

	kim.put(f'/admin/users/{kim_id}/ai', {'allowed': True}, expect=403)
	kim.get('/admin/gemini', expect=403)
	admin.put(f'/admin/users/{kim_id}/ai', {'allowed': 'no'}, expect=400)
	admin.put('/admin/users/999/ai', {'allowed': False}, expect=404)

	admin.put(f'/admin/users/{kim_id}/ai', {'allowed': False})
	assert kim_id not in admin.get('/admin/gemini')['allowed_user_ids']
	assert 'gemini' not in features(kim)
	res = kim._call('POST', GENERATE, json={'contents': []}, expect=403)
	assert res.json()['error']['status'] == 'PERMISSION_DENIED'
	assert google == []
	assert 'gemini' in features(api)  # the admin still may

	admin.put(f'/admin/users/{kim_id}/ai', {'allowed': True})
	assert 'gemini' in features(kim)


def test_key_from_the_environment(api, client, config, monkeypatch, google):
	monkeypatch.setenv('BASIL_GEMINI_API_KEY', KEY)
	admin = session_api(client)
	assert admin.get('/admin/gemini')['source'] == 'environment'
	assert 'gemini' in features(api)

	# A key saved on the admin page takes its place, and removing it goes back to the environment's
	other = 'AIzaSyOtherKey-9876543210zyxwvutsrq'
	admin.put('/admin/settings', {'gemini_api_key': other})
	api.post(GENERATE, {'contents': []})
	assert google[-1].headers['x-goog-api-key'] == other
	admin.put('/admin/settings', {'gemini_api_key': ''})
	assert admin.get('/admin/gemini')['source'] == 'environment'
