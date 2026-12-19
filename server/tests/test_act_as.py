"""An admin acting as another user with the BASIL-ACT-AS header (deps.get_ctx)."""

import pytest

from conftest import Api


@pytest.fixture
def kid(api):
	"""A second user, not an admin, with an API key of their own."""
	api.post('/users', {'username': 'kid', 'password': 'kidkidkid'}, expect=204)
	user_id = next(u['id'] for u in api.get('/users') if u['username'] == 'kid')
	api.put(f'/users/{user_id}/permissions', {'permissions': []})  # new users start as admins
	key = api.post('/admin/api-keys', {'user_id': user_id, 'description': 'kid'})['api_key']
	return {'id': user_id, 'api': Api(api.client, key)}


def act(user_id):
	return {'headers': {'BASIL-ACT-AS': str(user_id)}}


def test_the_feature_is_listed(api):
	assert 'act_as' in api.get('/system/info')['server']['features']


def test_an_admin_becomes_the_other_user(api, kid):
	me = api.get('/admin/me', **act(kid['id']))
	assert me['user']['username'] == 'kid'
	assert me['is_admin'] is False
	assert me['acting_by']['username'] == 'admin'
	# Without the header, the admin is themselves again
	me = api.get('/admin/me')
	assert me['user']['username'] == 'admin' and me['acting_by'] is None


def test_what_is_booked_carries_their_name(api, product):
	api.post('/users', {'username': 'cook', 'password': 'cookcook'}, expect=204)
	cook = next(u['id'] for u in api.get('/users') if u['username'] == 'cook')
	api.post(f"/stock/products/{product['id']}/add", {'amount': 1}, **act(cook))
	log = api.get('/objects/stock_log')
	assert log[-1]['user_id'] == cook


def test_what_they_can_not_do_is_refused(api, kid, product):
	api.post(f"/stock/products/{product['id']}/add", {'amount': 1}, expect=403, **act(kid['id']))


def test_their_access_is_the_limit(api, kid):
	# Acting as a user who isn't an admin, the admin's own pages are refused
	api.get('/admin/devices', expect=403, **act(kid['id']))
	api.get('/admin/devices')


def test_only_an_admin_can_act_as_someone(api, kid):
	admin_id = api.get('/admin/me')['user']['id']
	kid['api'].get('/admin/me', expect=403, **act(admin_id))


def test_an_unknown_user_is_refused(api):
	api.get('/admin/me', expect=400, **act(999))
	api.get('/admin/me', expect=400, headers={'BASIL-ACT-AS': 'kid'})
