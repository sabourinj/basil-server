"""Removing chore executions from the log for good (POST /api/basil/chores/executions/delete)."""

from basil_server.db import Database
from test_chores import chore, current
from test_module_access import _set, _user


def _log(api, chore_id):
	return [r['id'] for r in api.get(f'/objects/chores_log?query[]=chore_id={chore_id}')]


def test_removes_them_and_the_chore_goes_back_to_its_last_real_one(api, config):
	c = chore(api, 'Water the Plants', period_type='yearly')
	real = api.post(f'/chores/{c}/execute', {'tracked_time': '2026-12-01 09:00:00'})['id']
	extras = [api.post(f'/chores/{c}/execute', {})['id'] for _ in range(3)]
	assert current(api, c)['next_estimated_execution_time'][:4] > '2028'
	got = api.post('/basil/chores/executions/delete', {'execution_ids': extras + [999999]})
	assert got == {'deleted': 3}
	assert _log(api, c) == [real]
	assert current(api, c)['next_estimated_execution_time'][:4] == '2027'
	# Activity no longer shows them, and what it noted about who made them is gone too
	ids = [i['id'] for i in api.get('/basil/activity?sources=chores')['items']]
	assert f'chores_log:{real}' in ids and not any(f'chores_log:{e}' in ids for e in extras)
	assert Database(config.db_path).scalar("SELECT COUNT(*) FROM basil_activity_origin WHERE source = 'chores_log' AND row_id IN (%s)"
		% ','.join(map(str, extras))) == 0
	assert 'chore_log_delete' in api.get('/system/info')['server']['features']


def test_for_those_who_manage_chores(api, client):
	c = chore(api, 'Bins')
	done = api.post(f'/chores/{c}/execute', {})['id']
	uid, sam = _user(api, client)
	_set(api, uid, chores='edit')
	assert sam.post('/basil/chores/executions/delete', {'execution_ids': [done]}, expect=403)
	_set(api, uid, chores='manage')
	assert sam.post('/basil/chores/executions/delete', {'execution_ids': [done]}) == {'deleted': 1}


def test_bad_requests(api):
	for body, says in [({}, 'Send'), ({'execution_ids': []}, 'Send'), ({'execution_ids': ['1']}, 'must be'),
			({'execution_ids': [True]}, 'must be'), ({'execution_ids': list(range(1, 5002))}, 'At most 5000')]:
		assert says in api.post('/basil/chores/executions/delete', body, expect=400)['error_message']
