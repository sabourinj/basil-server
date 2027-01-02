"""Dashboard insights (services/dashboard_insights.py): Gemini's sentences about one section's figures, with the
server's key."""

import json

import httpx
import pytest

from basil_server.services import dashboard_insights

from test_gemini import KEY, add_user, features

INSIGHTS = '/basil/dashboard/insights'
WRITTEN = {'insights': [
	{'tone': 'bad', 'text': 'Spending is up a lot on the 30 days before.'},
	{'tone': 'good', 'text': '  Nothing was   thrown out. '},
	{'tone': 'cheerful', 'text': 'A tone Basil has no colour for.'},
	{'tone': 'neutral', 'text': ''},
	{'tone': 'neutral', 'text': 'Fourth.'},
	{'tone': 'neutral', 'text': 'Fifth is one too many.'},
]}


@pytest.fixture(autouse=True)
def fresh_cache():
	dashboard_insights.clear_cache()
	yield
	dashboard_insights.clear_cache()


@pytest.fixture
def google(client):
	"""A fake Gemini: answers with `reply['json']`, or `reply['status']` and an error."""
	seen, reply = [], {'json': WRITTEN, 'status': 200}

	def handle(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		if reply['status'] != 200:
			return httpx.Response(reply['status'], json={'error': {'code': reply['status'], 'message': 'Quota used up', 'status': 'RESOURCE_EXHAUSTED'}})
		text = reply['json'] if isinstance(reply['json'], str) else json.dumps(reply['json'])
		return httpx.Response(200, json={'candidates': [{'content': {'parts': [{'text': text}]}}]})

	client.app.state.gemini_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	return seen, reply


def _buy(api, name, price, group=None):
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	body = {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu}
	if group:
		body['product_group_id'] = group
	pid = api.post('/objects/products', body)['created_object_id']
	api.post(f'/stock/products/{pid}/add', {'amount': 2, 'price': price})
	return pid


def test_offered_only_with_the_servers_key(api, config, google):
	seen, _ = google
	assert 'dashboard_insights' not in features(api)
	res = api._call('GET', INSIGHTS, expect=404)
	assert 'no Gemini API key' in res.json()['error_message']
	config.save_server_settings({'gemini_api_key': KEY})
	assert 'dashboard_insights' in features(api)
	assert seen == []


def test_gemini_reads_the_sections_figures_and_writes_insights(api, config, google):
	seen, _ = google
	config.save_server_settings({'gemini_api_key': KEY})
	group = api.post('/objects/product_groups', {'name': 'Dairy'})['created_object_id']
	_buy(api, 'Milk', 3.5, group)

	answer = api.get(INSIGHTS + '?section=stock&days=30')
	assert answer['section'] == 'stock' and answer['days'] == 30 and answer['cached'] is False
	assert answer['model'] == dashboard_insights.MODEL and answer['generated_at'].endswith('Z')
	# Tidied: at most four, no empty ones, spaces squeezed, an unknown tone made neutral
	assert answer['insights'] == [
		{'tone': 'bad', 'text': 'Spending is up a lot on the 30 days before.'},
		{'tone': 'good', 'text': 'Nothing was thrown out.'},
		{'tone': 'neutral', 'text': 'A tone Basil has no colour for.'},
		{'tone': 'neutral', 'text': 'Fourth.'},
	]

	sent = seen[-1]
	assert str(sent.url) == f'https://generativelanguage.googleapis.com/v1beta/models/{dashboard_insights.MODEL}:generateContent'
	assert sent.headers['x-goog-api-key'] == KEY
	body = json.loads(sent.content)
	assert body['generationConfig']['responseMimeType'] == 'application/json'
	assert 'insights' in body['systemInstruction']['parts'][0]['text']
	figures = json.loads(body['contents'][0]['parts'][0]['text'])
	assert figures['section'] == 'Stock' and figures['period']['days'] == 30 and figures['currency']
	shown = figures['on_screen']
	spent = next(f for f in shown['figures'] if f['name'] == 'Spent')
	assert (spent['now'], spent['before'], spent['better']) == (7, 0, 'down')
	by_group = next(c for c in shown['charts'] if c['title'] == 'Spent by group')
	assert by_group['biggest_first'] == {'Dairy': 7}
	assert 'by_week' in next(c for c in shown['charts'] if c['title'] == 'Spent')
	assert figures['details']['products'][0]['product'] == 'Milk'
	assert "Don't restate" in body['systemInstruction']['parts'][0]['text']
	assert KEY not in sent.content.decode()

	# Without section: the first one the caller can view
	assert api.get(INSIGHTS)['section'] == 'stock'


def test_kept_for_the_same_figures_until_they_change_or_a_refresh(api, config, google):
	seen, _ = google
	config.save_server_settings({'gemini_api_key': KEY})
	_buy(api, 'Bread', 2)

	api.get(INSIGHTS + '?section=stock')
	assert len(seen) == 1
	again = api.get(INSIGHTS + '?section=stock')
	assert again['cached'] is True and len(seen) == 1

	assert api.get(INSIGHTS + '?section=stock&refresh=1')['cached'] is False and len(seen) == 2
	api.get(INSIGHTS + '?section=stock&days=7')  # another period: other figures
	assert len(seen) == 3
	_buy(api, 'Butter', 4)  # new figures
	assert api.get(INSIGHTS + '?section=stock')['cached'] is False and len(seen) == 4


def test_gemini_failures(api, config, google):
	seen, reply = google
	config.save_server_settings({'gemini_api_key': KEY})

	reply['status'] = 429
	res = api._call('GET', INSIGHTS, expect=424)
	assert 'Quota used up' in res.json()['error_message']

	reply['status'] = 200
	for bad in ('not json', {'insights': []}, {'insights': [{'tone': 'good', 'text': '   '}]}):
		reply['json'] = bad
		api._call('GET', INSIGHTS + '?refresh=1', expect=424)

	api._call('GET', INSIGHTS + '?section=entity:999', expect=404)
	api._call('GET', INSIGHTS + '?days=0', expect=400)


def test_only_for_users_allowed_ai_and_dashboards(api, client, config, google):
	seen, _ = google
	config.save_server_settings({'gemini_api_key': KEY})
	from test_web import session_api
	admin = session_api(client)
	kim_id, kim = add_user(api, client, 'kim')
	admin.put(f'/admin/users/{kim_id}/ai', {'allowed': False})
	assert 'dashboard_insights' not in features(kim)
	res = kim._call('GET', INSIGHTS, expect=None)
	assert res.status_code == 403
	assert seen == []


def _day(n):
	import datetime as dt
	return (dt.date.today() + dt.timedelta(days=n)).isoformat()


def test_details_dig_into_products_prices_stores_and_whats_on_hand(api, config):
	"""What the tiles don't show: services/dashboard_details.py."""
	from basil_server.db import Database
	from basil_server.services import dashboard, dashboard_details
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	corner = api.post('/objects/shopping_locations', {'name': 'Corner shop'})['created_object_id']
	market = api.post('/objects/shopping_locations', {'name': 'Market'})['created_object_id']

	def product(name, **more):
		return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu, **more})['created_object_id']

	def buy(pid, price, day, store=None, amount=1, due=None):
		body = {'amount': amount, 'price': price, 'purchased_date': _day(day), 'best_before_date': due or '2999-12-31'}
		if store:
			body['shopping_location_id'] = store
		return api.post(f'/stock/products/{pid}/add', body)

	coffee = product('Coffee')
	buy(coffee, 8, -200, market)
	buy(coffee, 8, -150, market)
	buy(coffee, 12, -5, corner)  # 50% over its usual 8, and Market was cheaper
	bread = product('Bread')
	for d in (-20, -14, -8, -2):
		buy(bread, 3, d, corner, due=_day(d + 4))
	api.post(f'/stock/products/{bread}/consume', {'amount': 2, 'spoiled': True})
	yogurt = product('Yogurt')
	buy(yogurt, 2, -1, market, amount=3, due=_day(2))
	product('Rice', min_stock_amount=2)

	p = dashboard.period(30)
	board = {**p, 'currency': 'USD'}
	details = dashboard_details.stock_details(Database(config.db_path), board)

	by_name = {x['product']: x for x in details['products']}
	assert by_name['Bread']['times_bought'] == 4 and by_name['Bread']['spent'] == 12 and by_name['Bread']['stores'] == ['Corner shop']
	assert by_name['Coffee']['price_per_unit'] == 12 and by_name['Coffee']['usual_price_per_unit'] == 8
	change = details['price_changes'][0]
	assert change['product'] == 'Coffee' and change['change_pct'] == 50
	assert change['cheapest_this_year'] == {'store': 'Market', 'price_per_unit': 8}
	assert [s['store'] for s in details['stores']][:2] == ['Corner shop', 'Market']
	assert details['thrown_out'][0]['product'] == 'Bread' and details['thrown_out'][0]['times'] >= 1
	assert details['thrown_out'][0]['avg_days_past_due'] is not None
	assert details['biggest_purchases'][0]['cost'] == 12
	assert any(b['product'] == 'Bread' and b['times'] == 4 and b['every_days'] == 6 and b['days_since_last'] == 2
		for b in details['buying_rhythm'])
	hand = details['on_hand']
	assert any(i['product'] == 'Yogurt' and i['days_left'] == 2 and i['amount'] == 3 for i in hand['due_in_7_days'])
	assert any(i['product'] == 'Coffee' for i in hand['sitting_unused_60_days'])  # bought 200 days ago, never used
	assert hand['below_minimum'] == [{'product': 'Rice', 'short_by': 2}]


def test_details_count_a_generic_products_brands(api, config):
	"""A generic product with a minimum isn't below it while its brands are in stock, and buying brands in turn
	is one rhythm for the generic product, with what's on hand (sabourinj/Basil#72)"""
	from basil_server.db import Database
	from basil_server.services import dashboard, dashboard_details
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']

	def product(name, **more):
		return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu, **more})['created_object_id']

	def buy(pid, day, amount=1):
		api.post(f'/stock/products/{pid}/add', {'amount': amount, 'price': 1, 'purchased_date': _day(day), 'best_before_date': '2999-12-31'})

	water = product('Distilled Water', min_stock_amount=2)
	buy(product('Refreshe Distilled Water', parent_product_id=water), -3, amount=3)
	soap = product('Soap', min_stock_amount=2)
	buy(product('Bar Soap', parent_product_id=soap), -3, amount=1)
	milk = product('Milk')
	kirkland = product('Kirkland Milk', parent_product_id=milk)
	other = product('Other Milk', parent_product_id=milk)
	for d in (-40, -26, -12):
		buy(kirkland, d)
	buy(other, -2)

	details = dashboard_details.stock_details(Database(config.db_path), {**dashboard.period(30), 'currency': 'USD'})

	below = {b['product']: b for b in details['on_hand']['below_minimum']}
	assert 'Distilled Water' not in below
	assert below['Soap'] == {'product': 'Soap', 'short_by': 1}
	rhythm = {b['product']: b for b in details['buying_rhythm']}
	assert 'Kirkland Milk' not in rhythm
	assert rhythm['Milk']['times'] == 4 and rhythm['Milk']['days_since_last'] == 2
	assert rhythm['Milk']['brands_bought'] == ['Kirkland Milk', 'Other Milk']
	assert rhythm['Milk']['on_hand'] == 4
