import datetime as dt

from conftest import Api


def chore(api: Api, name, **fields) -> int:
	body = {'name': name, 'period_type': 'daily', 'period_interval': 1, 'start_date': '2026-01-01 08:00:00',
		'assignment_type': 'no-assignment', **fields}
	return api.post('/objects/chores', body)['created_object_id']


def current(api: Api, chore_id) -> dict:
	rows = api.get(f'/chores?query[]=chore_id={chore_id}')
	assert len(rows) == 1
	return rows[0]


def due(api: Api, chore_id):
	return current(api, chore_id)['next_estimated_execution_time']


def track(api: Api, chore_id, tracked_time=None, **body) -> dict:
	if tracked_time:
		body['tracked_time'] = tracked_time
	return api.post(f'/chores/{chore_id}/execute', body)


def user(api: Api, username, first_name) -> int:
	api.post('/users', {'username': username, 'first_name': first_name, 'password': 'pw'}, expect=204)
	return next(u['id'] for u in api.get('/users') if u['username'] == username)


def test_chores_are_on(api):
	assert api.get('/system/config')['FEATURE_FLAG_CHORES'] is True
	assert api.get('/chores') == []


def test_next_due_for_each_period_type(api):
	# Never done: due at the start date
	c = chore(api, 'Water plants')
	assert due(api, c) == '2026-01-01 08:00:00'

	# daily: n days after the last time, at the start date's time of day
	c = chore(api, 'Dishes', period_interval=2, start_date='2026-12-01 08:00:00')
	log = track(api, c, '2026-12-10 21:15:00')
	assert log['chore_id'] == c and log['tracked_time'] == '2026-12-10 21:15:00' and log['skipped'] == 0
	assert log['scheduled_execution_time'] == '2026-12-01 08:00:00'
	assert due(api, c) == '2026-12-12 08:00:00'
	assert current(api, c)['last_tracked_time'] == '2026-12-10 21:15:00'

	c = chore(api, 'Feed fish', period_type='hourly', period_interval=3)
	track(api, c, '2026-12-10 09:00:00')
	assert due(api, c) == '2026-12-10 12:00:00'

	# weekly: the next of the chosen weekdays (2026-12-14 is a Monday)
	c = chore(api, 'Bins', period_type='weekly', period_config='monday,thursday')
	track(api, c, '2026-12-14 10:00:00')
	assert due(api, c) == '2026-12-17 10:00:00'
	track(api, c, '2026-12-17 19:00:00')
	assert due(api, c) == '2026-12-21 19:00:00'

	# monthly: on period_days of the month after
	c = chore(api, 'Filters', period_type='monthly', period_days=15)
	track(api, c, '2026-12-03 10:00:00')
	assert due(api, c) == '2027-01-15 00:00:00'

	# yearly: on the start date's day the year after
	c = chore(api, 'Gutters', period_type='yearly', start_date='2025-03-20 07:00:00')
	track(api, c, '2026-03-25 18:00:00')
	assert due(api, c) == '2027-03-20 18:00:00'

	# adaptive: the average time between executions after the last one
	c = chore(api, 'Haircut', period_type='adaptive')
	track(api, c, '2026-11-01 10:00:00')
	track(api, c, '2026-11-03 10:00:00')
	assert due(api, c) == '2026-11-05 10:00:00'
	assert api.get(f'/chores/{c}')['average_execution_frequency_hours'] == 48

	# manually: never due
	c = chore(api, 'Defrost', period_type='manually', start_date=None)
	assert due(api, c) is None
	track(api, c)
	assert due(api, c) is None


def test_done_early_counts_as_the_due_one(api):
	"""Basil, not grocy: a scheduled chore done before it's due moves on to the next due date (migration 9005)."""
	# daily: due on the 12th, done on the 10th: next due the 13th, not the 12th again
	c = chore(api, 'Dishes', start_date='2026-12-01 08:00:00')
	track(api, c, '2026-12-11 09:00:00')
	assert due(api, c) == '2026-12-12 08:00:00'
	track(api, c, '2026-12-10 20:00:00')  # back-dated: earlier than the last one, so the last one stands
	assert due(api, c) == '2026-12-12 08:00:00'
	track(api, c, '2026-12-11 20:00:00')
	assert due(api, c) == '2026-12-13 08:00:00'
	# Undoing it brings the 12th back
	log = track(api, c, '2026-12-11 21:00:00')
	assert due(api, c) == '2026-12-14 08:00:00'
	api.post(f'/chores/executions/{log["id"]}/undo', expect=204)
	assert due(api, c) == '2026-12-13 08:00:00'

	# weekly on Mondays (2026-12-14, 21, 28): done on Saturday the 19th, next due the 28th
	c = chore(api, 'Bins', period_type='weekly', period_config='monday')
	track(api, c, '2026-12-14 10:00:00')
	assert due(api, c) == '2026-12-21 10:00:00'
	track(api, c, '2026-12-19 18:00:00')
	assert due(api, c) == '2026-12-28 10:00:00'

	# monthly on the 15th: done on January 10th, next due February 15th
	c = chore(api, 'Filters', period_type='monthly', period_days=15)
	track(api, c, '2026-12-03 10:00:00')
	assert due(api, c) == '2027-01-15 00:00:00'
	track(api, c, '2027-01-10 10:00:00')
	assert due(api, c) == '2027-02-15 00:00:00'

	# Done late runs from when it was done, as before
	c = chore(api, 'Sweep', period_interval=3, start_date='2026-12-01 08:00:00')
	track(api, c, '2026-12-01 09:00:00')
	assert due(api, c) == '2026-12-04 08:00:00'
	track(api, c, '2026-12-06 09:00:00')
	assert due(api, c) == '2026-12-09 08:00:00'

	# Hourly and adaptive still run from when they were done
	c = chore(api, 'Feed fish', period_type='hourly', period_interval=3)
	track(api, c, '2026-12-10 09:00:00')
	track(api, c, '2026-12-10 10:00:00')
	assert due(api, c) == '2026-12-10 13:00:00'


def test_track_date_only_and_rollover(api):
	c = chore(api, 'Vacuum', track_date_only=1, start_date='2026-12-01 00:00:00')
	log = track(api, c, '2026-12-10 21:15:00')
	assert log['tracked_time'] == '2026-12-10 00:00:00'
	assert due(api, c) == '2026-12-11 23:59:59'

	# A date without a time is taken as is
	c = chore(api, 'Mop', track_date_only=1, start_date='2026-12-01 00:00:00')
	assert track(api, c, '2026-12-12')['tracked_time'] == '2026-12-12 00:00:00'

	# rollover: an overdue chore stays due today rather than on its past date
	today = dt.date.today().isoformat()
	c = chore(api, 'Make bed', rollover=1, start_date='2026-01-01 08:00:00')
	assert due(api, c) == f'{today} 08:00:00'
	c = chore(api, 'Tidy', rollover=1, track_date_only=1, start_date='2026-01-01 00:00:00')
	assert due(api, c) == f'{today} 23:59:59'


def test_skip_and_undo(api):
	c = chore(api, 'Laundry', start_date='2026-12-01 08:00:00')
	first = track(api, c, '2026-12-10 09:00:00')
	assert due(api, c) == '2026-12-11 08:00:00'

	# A skip moves the next due date on but doesn't count as done
	skip = track(api, c, '2026-12-11 09:00:00', skipped=True)
	assert skip['skipped'] == 1
	assert due(api, c) == '2026-12-12 08:00:00'
	details = api.get(f'/chores/{c}')
	assert details['tracked_count'] == 1
	assert details['last_tracked'] == '2026-12-10 09:00:00'

	# Undoing puts the due date back
	assert api.post(f'/chores/executions/{skip["id"]}/undo', expect=204) is None
	assert due(api, c) == '2026-12-11 08:00:00'
	assert api.post(f'/chores/executions/{skip["id"]}/undo', expect=400)['error_message'] == \
		'Execution does not exist or was already undone'
	api.post(f'/chores/executions/{first["id"]}/undo', expect=204)
	assert due(api, c) == '2026-12-01 08:00:00'
	assert api.get(f'/chores/{c}')['tracked_count'] == 0

	# Undo also puts a weekly chore's due date back
	w = chore(api, 'Recycling', period_type='weekly', period_config='monday')
	track(api, w, '2026-12-07 10:00:00')
	last = track(api, w, '2026-12-14 10:00:00')
	assert due(api, w) == '2026-12-21 10:00:00'
	api.post(f'/chores/executions/{last["id"]}/undo', expect=204)
	assert due(api, w) == '2026-12-14 10:00:00'

	# Chores without a schedule can't be skipped
	m = chore(api, 'Descale', period_type='manually')
	assert api.post(f'/chores/{m}/execute', {'skipped': True}, expect=400)['error_message'] == \
		"Chores without a schedule can't be skipped"


def test_tracking_now_and_errors(api):
	c = chore(api, 'Sweep')
	before = dt.datetime.now().replace(microsecond=0)
	log = track(api, c)  # No tracked_time: now
	assert dt.datetime.fromisoformat(log['tracked_time']) >= before
	assert log['done_by_user_id'] == 1
	assert track(api, c, 'not a time')['tracked_time'][:10] == dt.date.today().isoformat()

	assert api.post('/chores/999/execute', expect=400)['error_message'] == 'Chore does not exist'
	assert api.get('/chores/999', expect=400)['error_message'] == 'Chore does not exist'
	assert api.post(f'/chores/{c}/execute', {'done_by': 999}, expect=400)['error_message'] == 'User does not exist'
	assert api.post('/chores/executions/999/undo', expect=400)

	# Inactive chores aren't listed
	api.put(f'/objects/chores/{c}', {'active': 0})
	assert api.get(f'/chores?query[]=chore_id={c}') == []


def test_details(api):
	bea = user(api, 'bea', 'Bea')
	c = chore(api, 'Windows', description='Inside and out', start_date='2026-12-01 08:00:00')
	empty = api.get(f'/chores/{c}')
	assert empty['chore']['name'] == 'Windows' and empty['chore']['description'] == 'Inside and out'
	assert empty['tracked_count'] == 0
	assert empty['last_tracked'] is None and empty['last_done_by'] is None
	assert empty['next_estimated_execution_time'] == '2026-12-01 08:00:00'
	assert empty['average_execution_frequency_hours'] is None

	track(api, c, '2026-12-05 08:00:00')
	track(api, c, '2026-12-08 08:00:00', done_by=bea)
	details = api.get(f'/chores/{c}')
	assert details['tracked_count'] == 2
	assert details['last_tracked'] == '2026-12-08 08:00:00'
	assert details['last_done_by']['display_name'] == 'Bea'
	assert 'password' not in details['last_done_by']
	assert details['next_estimated_execution_time'] == '2026-12-09 08:00:00'
	assert details['average_execution_frequency_hours'] == 72

	# Recent history, as clients read it
	log = api.get(f'/objects/chores_log?query[]=chore_id={c}&query[]=undone=0&order=tracked_time:desc')
	assert [r['tracked_time'] for r in log] == ['2026-12-08 08:00:00', '2026-12-05 08:00:00']


def test_assignments(api):
	al, bea = user(api, 'al', 'Al'), user(api, 'bea', 'Bea')
	c = chore(api, 'Cook', assignment_type='in-alphabetical-order', assignment_config=f'{bea},{al}')
	assert current(api, c)['next_execution_assigned_user'] is None

	api.post('/chores/executions/calculate-next-assignments', {'chore_id': c}, expect=204)
	row = current(api, c)
	assert row['next_execution_assigned_to_user_id'] == al
	assert row['next_execution_assigned_user']['display_name'] == 'Al'

	track(api, c, '2026-12-10 18:00:00', done_by=al)
	assert current(api, c)['next_execution_assigned_to_user_id'] == bea
	log = track(api, c, '2026-12-11 18:00:00', done_by=bea)
	assert current(api, c)['next_execution_assigned_to_user_id'] == al
	api.post(f'/chores/executions/{log["id"]}/undo', expect=204)
	assert current(api, c)['next_execution_assigned_to_user_id'] == bea
	assert api.get(f'/chores/{c}')['next_execution_assigned_user']['id'] == bea

	# who-least-did-first
	w = chore(api, 'Bathroom', assignment_type='who-least-did-first', assignment_config=f'{al},{bea}')
	track(api, w, '2026-12-10 18:00:00', done_by=al)
	track(api, w, '2026-12-11 18:00:00', done_by=al)
	assert current(api, w)['next_execution_assigned_to_user_id'] == bea

	# random picks one of the assigned users
	r = chore(api, 'Shopping', assignment_type='random', assignment_config=f'{al},{bea}')
	track(api, r)
	assert current(api, r)['next_execution_assigned_to_user_id'] in (al, bea)

	# A one-off reassignment is used once, then the rotation carries on
	api.put(f'/objects/chores/{c}', {'rescheduled_next_execution_assigned_to_user_id': al})
	api.post('/chores/executions/calculate-next-assignments', expect=204)  # all chores
	assert current(api, c)['next_execution_assigned_to_user_id'] == al
	assert current(api, c)['is_reassigned'] == 1
	track(api, c, '2026-12-12 18:00:00', done_by=al)
	row = current(api, c)
	assert row['is_reassigned'] == 0 and row['next_execution_assigned_to_user_id'] == bea

	# no-assignment clears it
	api.put(f'/objects/chores/{c}', {'assignment_type': 'no-assignment'})
	api.post('/chores/executions/calculate-next-assignments', {'chore_id': c}, expect=204)
	assert current(api, c)['next_execution_assigned_user'] is None


def test_reschedule_is_used_once(api):
	c = chore(api, 'Oven', start_date='2026-12-01 08:00:00', rescheduled_date='2026-12-24 08:00:00')
	row = current(api, c)
	assert row['next_estimated_execution_time'] == '2026-12-24 08:00:00' and row['is_rescheduled'] == 1
	# Done before the day it was moved to counts as that one (migration 9005), so the next is the day after
	track(api, c, '2026-12-20 09:00:00')
	row = current(api, c)
	assert row['is_rescheduled'] == 0 and row['next_estimated_execution_time'] == '2026-12-25 08:00:00'


def test_consumes_a_product_on_execution(api, product):
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 2})
	c = chore(api, 'Descale kettle', consume_product_on_execution=1, product_id=pid, product_amount=1.5)
	track(api, c)
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 0.5
	assert 'not enough is in stock' in api.post(f'/chores/{c}/execute', expect=400)['error_message']
	track(api, c, skipped=True)  # Skipping consumes nothing
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 0.5


def test_merge_is_not_implemented(api):
	c = chore(api, 'Dust')
	assert api.post(f'/chores/{c}/merge/{c}', expect=501)['error_message']


def test_two_chores_can_share_a_name(api):
	"""Migration 9017: one "Pack snacks" per child, each assigned to its own person and done on its own."""
	connor, cooper = user(api, 'connor', 'Connor'), user(api, 'cooper', 'Cooper')
	a = chore(api, 'Pack snacks', assignment_type='who-least-did-first', assignment_config=str(connor))
	b = chore(api, 'Pack snacks', assignment_type='who-least-did-first', assignment_config=str(cooper))
	assert a != b
	for c in (a, b):
		api.post('/chores/executions/calculate-next-assignments', {'chore_id': c}, expect=204)
	assert current(api, a)['next_execution_assigned_to_user_id'] == connor
	assert current(api, b)['next_execution_assigned_to_user_id'] == cooper
	track(api, a, '2026-01-01 08:00:00')
	assert current(api, a)['last_tracked_time'].startswith('2026-01-01')
	assert current(api, b)['last_tracked_time'] is None
	# The table's triggers came through: a start date fills in, and deleting a chore takes its log
	assert api.get(f'/objects/chores/{a}')['start_date']
	api.delete(f'/objects/chores/{a}')
	assert api.get(f'/objects/chores_log?query[]=chore_id={a}') == []


def test_migration_9017_keeps_chores_ids_and_triggers(tmp_path, monkeypatch):
	"""An existing database, migrated before 9017: its chores keep their ids, log, triggers and next id."""
	import sqlite3

	from basil_server import db as db_module
	from basil_server.config import Config
	from basil_server.db import migrate

	config = Config(tmp_path / 'data')
	monkeypatch.setattr(db_module, 'PHP_MIGRATIONS', db_module.PHP_MIGRATIONS - {9017})
	migrate(config)
	monkeypatch.undo()
	con = sqlite3.connect(config.db_path)
	con.execute("INSERT INTO chores (id, name, period_type) VALUES (7, 'Pack snacks', 'daily')")
	con.execute("INSERT INTO chores (id, name, period_type) VALUES (9, 'Feed fish', 'daily')")
	con.execute("DELETE FROM chores WHERE id = 9")
	con.execute("INSERT INTO chores_log (chore_id, tracked_time) VALUES (7, '2026-01-02 08:00:00')")
	con.commit()
	try:
		con.execute("INSERT INTO chores (name, period_type) VALUES ('Pack snacks', 'daily')")
		raise AssertionError('names were unique before 9017')
	except sqlite3.IntegrityError:
		pass
	con.close()

	assert migrate(config) == 1
	con = sqlite3.connect(config.db_path)
	try:
		con.execute("INSERT INTO chores (name, period_type) VALUES ('Pack snacks', 'daily')")
		ids = [r[0] for r in con.execute("SELECT id FROM chores WHERE name = 'Pack snacks' ORDER BY id")]
		assert ids == [7, 10]  # 9 was used once, so the next is 10
		assert con.execute('SELECT start_date FROM chores WHERE id = 10').fetchone()[0]  # trigger
		assert con.execute('SELECT COUNT(*) FROM chores_current').fetchone()[0] == 2  # views read the new table
		con.execute('DELETE FROM chores WHERE id = 7')
		assert con.execute('SELECT COUNT(*) FROM chores_log WHERE chore_id = 7').fetchone()[0] == 0  # trigger
		names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE tbl_name = 'chores' ORDER BY name")]
		assert 'ix_chores_performance1' in names and 'cascade_chore_removal' in names and 'chores_9017_old' not in names
	finally:
		con.close()


# ------------------------------------------------------------------ pauses (migration 9030)

def _day(n=0) -> dt.date:
	return dt.date.today() + dt.timedelta(days=n)


def pause(api: Api, chore_id, until, start=None, expect=204):
	body = {'paused_from': start and str(start), 'paused_until': until and str(until)}
	return api.put(f'/objects/chores/{chore_id}', body, expect=expect)


def test_a_pause_moves_what_falls_in_it_to_after_it(api):
	assert 'chore_pause' in api.get('/system/info')['server']['features']
	# A daily chore, done today: due tomorrow, until a pause from tomorrow for ten days
	c = chore(api, 'Pack snacks', start_date=f'{_day(-30)} 07:00:00')
	track(api, c, f'{_day()} 07:05:00')
	assert due(api, c) == f'{_day(1)} 07:00:00'
	pause(api, c, _day(10), _day(1))
	row = current(api, c)
	assert row['next_estimated_execution_time'] == f'{_day(11)} 07:00:00'
	assert (row['paused_from'], row['paused_until'], row['is_paused']) == (str(_day(1)), str(_day(10)), 0)
	# Taken off, it's due as before
	pause(api, c, None)
	row = current(api, c)
	assert row['next_estimated_execution_time'] == f'{_day(1)} 07:00:00'
	assert (row['paused_from'], row['paused_until'], row['is_paused']) == (None, None, 0)


def test_a_pause_from_now_takes_overdue_ones_too(api):
	c = chore(api, 'Pack snacks', start_date=f'{_day(-30)} 07:00:00')
	track(api, c, f'{_day(-5)} 07:00:00')  # due four days ago
	pause(api, c, _day(3))
	row = current(api, c)
	assert row['next_estimated_execution_time'] == f'{_day(4)} 07:00:00' and row['is_paused'] == 1
	# A pause that hasn't started leaves an overdue one overdue
	pause(api, c, _day(6), _day(2))
	assert due(api, c) == f'{_day(-4)} 07:00:00'


def test_a_pause_that_ended_leaves_the_day_after_it(api):
	c = chore(api, 'Pack snacks', start_date=f'{_day(-30)} 07:00:00')
	track(api, c, f'{_day(-10)} 07:00:00')
	pause(api, c, _day(-2), _day(-8))
	row = current(api, c)
	# Not done since: due the day after it ended, and the apps no longer see it
	assert row['next_estimated_execution_time'] == f'{_day(-1)} 07:00:00'
	assert (row['paused_from'], row['paused_until'], row['is_paused']) == (None, None, 0)


def test_after_a_pause_each_schedule_picks_up_on_its_own_day(api):
	until = _day(10)
	# weekly: the first of its weekdays after the pause
	c = chore(api, 'Bins', period_type='weekly', period_config='monday,thursday', start_date=f'{_day(-30)} 07:00:00')
	pause(api, c, until, _day(-30))
	first = min(until + dt.timedelta(days=n) for n in range(1, 8) if (until + dt.timedelta(days=n)).weekday() in (0, 3))
	assert due(api, c)[:10] == str(first)
	# monthly: its day of the month, this month or the next
	c = chore(api, 'Filters', period_type='monthly', period_days=until.day, start_date=f'{_day(-30)} 00:00:00')
	pause(api, c, until, _day(-30))
	nxt = (until.replace(day=1) + dt.timedelta(days=32)).replace(day=until.day)
	assert due(api, c) == f'{nxt} 00:00:00'
	# yearly: its day of the year, here the one after the pause's end in the year after
	c = chore(api, 'Gutters', period_type='yearly', start_date=f'{until.replace(year=until.year - 2)} 07:00:00')
	pause(api, c, until, _day(-30))
	assert due(api, c) == f'{until.replace(year=until.year + 1)} 07:00:00'
	# manually: never due, paused or not
	c = chore(api, 'Defrost', period_type='manually', start_date=None)
	pause(api, c, until)
	assert due(api, c) is None


def test_a_pause_needs_an_end_after_its_start(api):
	c = chore(api, 'Pack snacks')
	pause(api, c, None, _day(1), expect=400)
	pause(api, c, _day(1), _day(5), expect=400)
	pause(api, c, 'soon', expect=400)
	pause(api, c, _day(5), _day(5))
