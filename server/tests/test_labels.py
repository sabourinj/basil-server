"""Label printing through grocy's label printer webhook, against a fake brother_ql label service."""

import json
from urllib.parse import parse_qsl

import httpx
import pytest

from basil_server.services import labels
from test_web import session_api

PRINTER = 'http://printer.test:8000/print'


@pytest.fixture
def printer(config):
	"""A fake label service. printer.test prints; offline.test can't be reached, jammed.test answers 500 and
	slow.test never answers. Each request's payload is kept, JSON or form."""
	seen = []

	def handle(request: httpx.Request) -> httpx.Response:
		host = request.url.host
		if host == 'offline.test':
			raise httpx.ConnectError('connection refused')
		if host == 'slow.test':
			raise httpx.ReadTimeout('timed out')
		if request.headers.get('content-type', '').startswith('application/json'):
			body = json.loads(request.content)
		else:
			body = dict(parse_qsl(request.content.decode(), keep_blank_values=True))
		seen.append({'url': str(request.url), 'body': body})
		if host == 'jammed.test':
			return httpx.Response(500, text='Printer out of labels')
		return httpx.Response(200, text='OK')

	config.label_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	config.settings['LABEL_PRINTER_WEBHOOK'] = PRINTER
	config.settings['FEATURE_FLAG_LABEL_PRINTER'] = True
	return seen


def entry_of(api, pid):
	return api.get(f'/stock/products/{pid}/entries')[0]


def test_product_and_stock_entry_labels_reach_the_printer(api, product, printer):
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 1, 'best_before_date': '2031-05-05'})
	entry = entry_of(api, pid)

	label = api.get(f"/stock/entry/{entry['id']}/printlabel")
	sent = printer[-1]
	assert sent['url'] == PRINTER
	body = sent['body']
	# What brotherql_grocylabels reads: the name, the code, the due date and the stock entry's dates
	assert body['product'] == 'Milk'
	assert body['grocycode'] == f"grcy:p:{pid}:{entry['stock_id']}"
	assert body['due_date'] == 'DD: 2031-05-05'
	assert body['stock_entry']['purchased_date'] == entry['purchased_date']
	assert body['stock_entry']['id'] == entry['id']
	assert body['details']['product']['name'] == 'Milk'
	assert body['font_family'] == 'Source Sans Pro (Regular)'  # LABEL_PRINTER_PARAMS
	assert label == body  # the route returns what it sent, as grocy does

	api.get(f'/stock/products/{pid}/printlabel')
	assert printer[-1]['body']['grocycode'] == f'grcy:p:{pid}' and 'stock_entry' not in printer[-1]['body']


def test_form_fields_when_hook_json_is_off(api, product, printer, config):
	config.settings['LABEL_PRINTER_HOOK_JSON'] = False
	config.settings['LABEL_PRINTER_PARAMS'] = {}
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 1, 'best_before_date': '2031-05-05', 'note': 'Leftover'})
	entry = entry_of(api, pid)
	api.get(f"/stock/entry/{entry['id']}/printlabel")
	body = printer[-1]['body']
	# PHP's form encoding, which brotherql_grocylabels reads as stock_entry[...]
	assert body['product'] == 'Milk'
	assert body['stock_entry[purchased_date]'] == entry['purchased_date']
	assert body['stock_entry[note]'] == 'Leftover'
	assert body['details[product][name]'] == 'Milk'
	assert 'font_family' not in body


def test_recipe_and_chore_labels(api, printer):
	rid = api.post('/objects/recipes', {'name': 'Soup'})['created_object_id']
	assert api.get(f'/recipes/{rid}/printlabel')['grocycode'] == f'grcy:r:{rid}'
	assert printer[-1]['body']['recipe'] == 'Soup'

	cid = api.post('/objects/chores', {'name': 'Dust', 'period_type': 'manually'})['created_object_id']
	assert api.get(f'/chores/{cid}/printlabel')['grocycode'] == f'grcy:c:{cid}'
	assert printer[-1]['body']['chore'] == 'Dust'


def test_errors_the_apps_can_show(api, product, config, printer):
	pid = product['id']

	config.settings['LABEL_PRINTER_WEBHOOK'] = ''
	res = api.get(f'/stock/products/{pid}/printlabel', expect=400)
	assert 'No label printer is set up' in res['error_message']

	config.settings['LABEL_PRINTER_WEBHOOK'] = 'http://offline.test/print'
	res = api.get(f'/stock/products/{pid}/printlabel', expect=502)
	assert "Couldn't reach the label printer at http://offline.test/print" in res['error_message']

	config.settings['LABEL_PRINTER_WEBHOOK'] = 'http://jammed.test/print'
	res = api.get(f'/stock/products/{pid}/printlabel', expect=502)
	assert res['error_message'] == 'The label printer at http://jammed.test/print answered 500: Printer out of labels'

	config.settings['LABEL_PRINTER_WEBHOOK'] = 'http://slow.test/print'
	res = api.get(f'/stock/products/{pid}/printlabel', expect=502)
	assert "didn't answer within" in res['error_message']

	res = api.get('/stock/entry/9999/printlabel', expect=400)
	assert res['error_message'] == 'Stock entry does not exist'


def test_client_side_printing_sends_nothing(api, product, config, printer):
	"""LABEL_PRINTER_RUN_SERVER off: grocy left the webhook to the browser, so the route only returns the data."""
	config.settings['LABEL_PRINTER_RUN_SERVER'] = False
	config.settings['LABEL_PRINTER_WEBHOOK'] = ''
	assert api.get(f"/stock/products/{product['id']}/printlabel")['product'] == 'Milk'
	assert printer == []


def test_purchase_prints_a_label_per_unit_in_the_background(api, product, printer):
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 3, 'best_before_date': '2031-05-05', 'stock_label_type': 2})
	labels.wait_for_queue()
	entries = api.get(f'/stock/products/{pid}/entries')
	assert len(printer) == 3
	assert {p['body']['grocycode'] for p in printer} == {f"grcy:p:{pid}:{e['stock_id']}" for e in entries}

	api.post(f'/stock/products/{pid}/add', {'amount': 2, 'stock_label_type': 1})
	labels.wait_for_queue()
	assert len(printer) == 4
	api.post(f'/stock/products/{pid}/add', {'amount': 2, 'stock_label_type': 0})
	labels.wait_for_queue()
	assert len(printer) == 4


def test_purchase_works_with_the_printer_off(api, product, config, printer):
	config.settings['LABEL_PRINTER_WEBHOOK'] = 'http://offline.test/print'
	pid = product['id']
	api.post(f'/stock/products/{pid}/add', {'amount': 2, 'stock_label_type': 2})
	labels.wait_for_queue()
	assert api.get(f'/stock/products/{pid}')['stock_amount'] == 2


def test_automatic_labels_need_the_feature_flag(api, product, config, printer):
	config.settings['FEATURE_FLAG_LABEL_PRINTER'] = False
	api.post(f"/stock/products/{product['id']}/add", {'amount': 1, 'stock_label_type': 1})
	labels.wait_for_queue()
	assert printer == []


def test_opening_reprints_when_the_due_date_changes(api, product, printer):
	pid = product['id']
	api.put(f'/objects/products/{pid}', {'default_best_before_days_after_open': 2, 'auto_reprint_stock_label': 1})
	api.post(f'/stock/products/{pid}/add', {'amount': 1, 'best_before_date': '2031-05-05'})
	labels.wait_for_queue()
	assert printer == []
	api.post(f'/stock/products/{pid}/open', {'amount': 1})
	labels.wait_for_queue()
	assert len(printer) == 1 and printer[0]['body']['due_date'] != 'DD: 2031-05-05'


def test_admin_page_sets_the_printer(api, client, config, printer):
	config.settings['LABEL_PRINTER_WEBHOOK'] = ''
	config.settings['FEATURE_FLAG_LABEL_PRINTER'] = False
	admin = session_api(client)
	assert admin.get('/admin/me')['label_printer'] == {'webhook': None, 'source': None, 'run_server': True, 'suggested': None}
	assert api.get('/system/config')['FEATURE_FLAG_LABEL_PRINTER'] is False

	admin.put('/admin/settings', {'label_printer_webhook': 'printer.test'}, expect=400)
	admin.put('/admin/settings', {'label_printer_webhook': PRINTER})
	assert json.loads((config.data_dir / 'basil-settings.json').read_text())['label_printer_webhook'] == PRINTER
	assert admin.get('/admin/me')['label_printer'] == {'webhook': PRINTER, 'source': 'admin', 'run_server': True, 'suggested': None}
	# The apps show their print buttons when grocy's feature flag is on
	cfg = api.get('/system/config')
	assert cfg['FEATURE_FLAG_LABEL_PRINTER'] is True and cfg['LABEL_PRINTER_WEBHOOK'] == PRINTER

	test = admin.post('/admin/label-printer/test')
	assert printer[-1]['body']['product'] == 'Basil test label' == test['product']

	admin.put('/admin/settings', {'label_printer_webhook': ''})
	assert admin.get('/admin/me')['label_printer']['webhook'] is None
	assert 'No label printer' in admin.post('/admin/label-printer/test', expect=400)['error_message']


def test_admin_page_setting_wins_over_grocys(api, client, config, printer):
	admin = session_api(client)
	assert admin.get('/admin/me')['label_printer']['source'] == 'settings'
	admin.put('/admin/settings', {'label_printer_webhook': 'http://other.test/print'})
	admin.post('/admin/label-printer/test')
	assert printer[-1]['url'] == 'http://other.test/print'


def test_only_an_admin_sets_or_tests_the_printer(api, client, printer):
	api.post('/users', {'username': 'kid', 'password': 'kidkidkid'}, expect=204)
	user_id = next(u['id'] for u in api.get('/users') if u['username'] == 'kid')
	api.put(f'/users/{user_id}/permissions', {'permissions': []})
	kid = session_api(client, 'kid', 'kidkidkid')
	kid.put('/admin/settings', {'label_printer_webhook': PRINTER}, expect=403)
	kid.post('/admin/label-printer/test', expect=403)
	assert printer == []


def test_grocys_defaults_match_the_brother_ql_add_on(api, client, monkeypatch):
	"""2D grocycodes, JSON payloads, and under Home Assistant the add-on's address on offer."""
	cfg = api.get('/system/config')
	assert cfg['GROCYCODE_TYPE'] == '2D' and cfg['LABEL_PRINTER_HOOK_JSON'] is True and cfg['LABEL_PRINTER_RUN_SERVER'] is True
	monkeypatch.setenv('SUPERVISOR_TOKEN', 'x')
	admin = session_api(client)
	assert admin.get('/admin/me')['label_printer']['suggested'] == 'http://98a9a3ce-brotherql-grocylabels:8000/print'
