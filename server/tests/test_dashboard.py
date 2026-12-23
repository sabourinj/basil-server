"""Dashboards (services/dashboard.py, migration 9028): stock figures over a period beside the period before,
and each custom entity turned on for the dashboard."""

import datetime as dt

from basil_server.db import Database
from basil_server.services.dashboard import period

from test_field_log import _reading
from test_module_access import _set, _user

TODAY = dt.date.today()


def _day(n: int) -> str:
	return (TODAY + dt.timedelta(days=n)).isoformat()


def _section(board, key):
	return next(s for s in board['sections'] if s['key'] == key)


def _kpis(section):
	return {k['key']: (k['value'], k['previous']) for k in section['kpis']}


def _chart(section, key):
	return next(c for c in section['charts'] if c['key'] == key)


def test_the_period_and_its_buckets():
	p = period(30, '2026-12-22')
	assert (p['from'], p['to'], p['previous_from'], p['previous_to']) == ('2026-11-23', '2026-12-22', '2026-10-24', '2026-11-22')
	assert p['bucket'] == 'week'
	assert [b['start'] for b in p['buckets']] == ['2026-11-23', '2026-11-30', '2026-12-07', '2026-12-14', '2026-12-21']
	assert p['buckets'][-1] == {'start': '2026-12-21', 'end': '2026-12-22', 'label': 'Dec 21'}
	assert period(7, '2026-12-22')['bucket'] == 'day' and len(period(7, '2026-12-22')['buckets']) == 7
	year = period(365, '2026-12-22')
	assert year['bucket'] == 'month' and [b['label'] for b in year['buckets']][:2] == ['Dec', 'Jan'] and len(year['buckets']) == 13
	assert year['buckets'][0]['start'] == '2025-12-23' and year['buckets'][1]['start'] == '2026-01-01'


def test_stock_figures_beside_the_period_before(api, client, config):
	assert 'dashboards' in api.get('/system/info')['server']['features']
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	group = api.post('/objects/product_groups', {'name': 'Dairy'})['created_object_id']

	def product(name, **more):
		return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
			'qu_id_consume': qu, 'qu_id_price': qu, **more})['created_object_id']
	milk, bread = product('Milk', product_group_id=group), product('Bread')

	# Last period: a carton of milk for 10, still in the fridge
	api.post(f'/stock/products/{milk}/add', {'amount': 1, 'price': 10, 'best_before_date': _day(30)})
	db = Database(config.db_path)
	db.execute("UPDATE stock_log SET purchased_date = ? WHERE transaction_type = 'purchase'", [_day(-35)])
	db.close()

	# This period: two milks for 3 each, used in time; a bread for 4, thrown out
	api.post(f'/stock/products/{milk}/add', {'amount': 2, 'price': 3, 'best_before_date': _day(7)})
	api.post(f'/stock/products/{bread}/add', {'amount': 1, 'price': 4, 'best_before_date': _day(3)})
	api.post(f'/stock/products/{milk}/consume', {'amount': 2, 'spoiled': False})
	api.post(f'/stock/products/{bread}/consume', {'amount': 1, 'spoiled': True})

	board = api.get('/basil/dashboard?days=30')
	assert board['days'] == 30 and board['to'] == TODAY.isoformat() and board['currency'] == 'USD'
	stock = _section(board, 'stock')
	assert _kpis(stock) == {'spent': (10, 10), 'thrown_out': (50.0, None), 'thrown_out_value': (4, 0),
		'used_in_time': (50.0, None), 'bought': (2, 1), 'used': (1, 0)}
	k = {x['key']: x for x in stock['kpis']}
	assert k['spent']['better'] == 'down' and k['used_in_time']['better'] == 'up' and k['bought']['better'] is None
	assert k['thrown_out']['label'] == 'Thrown out' and k['thrown_out']['detail'] == '1 of 2 things finished'
	assert k['used_in_time']['detail'] == '1 of 2 things with a date'

	assert sum(_chart(stock, 'spent')['series'][0]['values']) == 10
	used, thrown = _chart(stock, 'used_thrown')['series']
	assert (used['label'], sum(used['values']), thrown['label'], sum(thrown['values'])) == ('Used', 1, 'Thrown out', 1)
	assert len(used['values']) == len(board['buckets'])
	assert _chart(stock, 'spent_by_group')['rows'] == [{'label': 'Dairy', 'value': 6}, {'label': 'No group', 'value': 4}]
	assert _chart(stock, 'thrown_most')['rows'] == [{'label': 'Bread', 'value': 1}]

	# An undone purchase doesn't count; a wrong period is refused
	undo = api.post(f'/stock/products/{bread}/add', {'amount': 1, 'price': 50})
	api.post(f'/stock/bookings/{undo[0]["id"]}/undo', expect=204)
	assert _kpis(_section(api.get('/basil/dashboard?days=30'), 'stock'))['spent'] == (10, 10)
	api.get('/basil/dashboard?days=0', expect=400)
	api.get('/basil/dashboard?days=week', expect=400)
	api.get('/basil/dashboard?to=yesterday', expect=400)


def test_stock_is_only_for_who_can_view_it(api, client):
	uid, sam = _user(api, client)
	assert [s['key'] for s in sam.get('/basil/dashboard')['sections']] == ['stock']
	_set(api, uid, stock='none')
	assert sam.get('/basil/dashboard')['sections'] == []


def test_dashboards_is_a_module(api, client):
	uid, sam = _user(api, client)
	assert 'dashboards' in [m['key'] for m in api.get(f'/admin/users/{uid}/modules')['modules']]
	assert sam.get('/basil/me/modules')['dashboards'] == 'edit'
	# View is enough to see them...
	_set(api, uid, dashboards='view')
	assert [s['key'] for s in sam.get('/basil/dashboard')['sections']] == ['stock']
	# ...and None hides them, whatever the person can see elsewhere
	_set(api, uid, dashboards='none')
	assert sam.get('/basil/me/modules')['dashboards'] == 'none'
	assert sam.get('/basil/dashboard', expect=403)['error_message'] == "You don't have access to see Dashboards"
	assert sam.get('/stock') == []


def test_an_entity_on_the_dashboard(api, client):
	entity, minutes, book = _reading(api)
	genre = api.post('/objects/userfields', {'entity': 'userentity-reading', 'name': 'genre', 'caption': 'Genre',
		'type': 'preset-list', 'config': 'Fiction\nFacts'})['created_object_id']
	api.put(f'/userfields/userentity-reading/{book}', {'genre': 'Fiction'})
	other = api.post('/objects/userobjects', {'userentity_id': entity})['created_object_id']
	api.put(f'/userfields/userentity-reading/{other}', {'genre': 'Facts'})
	third = api.post('/objects/userobjects', {'userentity_id': entity})['created_object_id']
	api.put(f'/userfields/userentity-reading/{third}', {'genre': 'Fiction'})

	# Off until it's turned on
	assert api.get(f'/objects/userentities/{entity}')['show_on_dashboard'] == 0
	assert [s['key'] for s in api.get('/basil/dashboard')['sections']] == ['stock']
	api.put(f'/objects/userentities/{entity}', {'show_on_dashboard': True})
	assert api.get(f'/objects/userentities/{entity}')['show_on_dashboard'] == 1

	sam_id, sam = _user(api, client)
	scanner_id, _ = _user(api, client, 'scanner')
	api.put(f'/admin/users/{scanner_id}/modules', {'service': True}, expect=200)
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': sam_id, 'amount': 30})
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': other, 'user_id': sam_id, 'amount': 20})
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'amount': 15})
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': scanner_id, 'amount': 5})
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': sam_id, 'amount': 99, 'at': _day(-40)})

	board = api.get('/basil/dashboard?days=30')
	reading = _section(board, f'entity:{entity}')
	assert reading['title'] == 'Reading' and reading['entity_id'] == entity
	assert _kpis(reading) == {'added': (3, 0), f'log:{minutes}': (70, 99)}
	log_kpi = reading['kpis'][1]
	assert (log_kpi['label'], log_kpi['unit'], log_kpi['kind'], log_kpi['detail']) == ('Minutes', 'minutes', 'amount', '4 entries')
	# People by name; a service account isn't one of them
	assert _chart(reading, f'log:{minutes}:people')['rows'] == [{'label': 'Sam', 'value': 50}, {'label': 'admin', 'value': 15},
		{'label': 'Someone', 'value': 5}]
	bars = _chart(reading, f'log:{minutes}')
	assert [s['label'] for s in bars['series']] == ['Sam', 'admin', 'Someone'] and sum(bars['series'][0]['values']) == 50
	assert _chart(reading, f'list:{genre}')['rows'] == [{'label': 'Fiction', 'value': 2}, {'label': 'Facts', 'value': 1}]
	assert _chart(reading, f'list:{genre}')['title'] == 'Added by genre'
	assert sum(_chart(reading, 'added')['series'][0]['values']) == 3

	# Sam sees it only while they can view the list
	_set(api, sam_id, **{f'entity:{entity}': 'none'})
	assert [s['key'] for s in sam.get('/basil/dashboard')['sections']] == ['stock']
	_set(api, sam_id, **{f'entity:{entity}': 'view'})
	assert [s['key'] for s in sam.get('/basil/dashboard')['sections']] == ['stock', f'entity:{entity}']
	# ...and only a manager turns it off
	sam.put(f'/objects/userentities/{entity}', {'show_on_dashboard': 0}, expect=403)
	api.put(f'/objects/userentities/{entity}', {'show_on_dashboard': 'false'})
	assert [s['key'] for s in sam.get('/basil/dashboard')['sections']] == ['stock']
