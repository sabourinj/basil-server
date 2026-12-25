"""/mcp (routers/mcp.py, services/mcp_tools.py): the household as tools for an AI assistant."""
import json

import pytest

from conftest import Api


class Mcp:
	"""Talks JSON-RPC to /mcp with a key, as an MCP client does."""

	def __init__(self, client, key, header='bearer'):
		self.client, self.key, self.header, self.n = client, key, header, 0

	def headers(self):
		if self.header == 'bearer':
			return {'Authorization': f'Bearer {self.key}'}
		return {'GROCY-API-KEY': self.key}

	def rpc(self, method, params=None, expect=200):
		self.n += 1
		res = self.client.post('/mcp', json={'jsonrpc': '2.0', 'id': self.n, 'method': method, 'params': params or {}},
			headers=self.headers())
		assert res.status_code == expect, res.text
		return res.json()

	def call(self, name, **arguments):
		"""A tool's answer: its result, or the error text when it refused."""
		res = self.rpc('tools/call', {'name': name, 'arguments': arguments})['result']
		if res['isError']:
			return {'error': res['content'][0]['text']}
		assert json.loads(res['content'][0]['text']) == res['structuredContent']
		return res['structuredContent']


@pytest.fixture
def mcp(client, api):
	return Mcp(client, api.key)


def _user(api, client, name):
	api.post('/users', {'username': name, 'password': name * 3, 'first_name': name.title()}, expect=204)
	uid = [u for u in api.get('/users') if u['username'] == name][0]['id']
	key = api.post('/admin/api-keys', {'user_id': uid, 'description': 'Claude'})['api_key']
	return uid, key


# ------------------------------------------------------------------------------------------------ protocol

def test_initialize_and_list_tools(mcp):
	init = mcp.rpc('initialize', {'protocolVersion': '2025-06-18', 'capabilities': {}, 'clientInfo': {'name': 't', 'version': '1'}})
	assert init['result']['protocolVersion'] == '2025-06-18'
	assert init['result']['capabilities'] == {'tools': {'listChanged': False}}
	assert init['result']['serverInfo']['name'] == 'basil-server'
	# A version it doesn't know gets its newest
	assert mcp.rpc('initialize', {'protocolVersion': '1999-01-01'})['result']['protocolVersion'] == '2025-11-25'
	tools = {t['name']: t for t in mcp.rpc('tools/list')['result']['tools']}
	assert {'get_stock', 'use_stock', 'add_to_shopping_list', 'plan_meal', 'complete_chore'} <= set(tools)
	for t in tools.values():
		assert t['inputSchema']['type'] == 'object' and t['description']
	assert tools['get_stock']['annotations']['readOnlyHint'] is True
	assert tools['remove_from_shopping_list']['annotations']['destructiveHint'] is True


def test_notifications_get_202_and_errors_are_json_rpc(client, mcp):
	res = client.post('/mcp', json={'jsonrpc': '2.0', 'method': 'notifications/initialized'}, headers=mcp.headers())
	assert res.status_code == 202 and not res.content
	assert mcp.rpc('nope')['error']['code'] == -32601
	assert mcp.rpc('tools/call', {'name': 'nope'})['error']['code'] == -32602
	res = client.post('/mcp', content=b'{not json', headers={**mcp.headers(), 'Content-Type': 'application/json'})
	assert res.status_code == 400 and res.json()['error']['code'] == -32700
	assert mcp.rpc('ping')['result'] == {}
	# A batch, as clients before 2025-06-18 may send
	res = client.post('/mcp', json=[{'jsonrpc': '2.0', 'id': 1, 'method': 'ping'},
		{'jsonrpc': '2.0', 'method': 'notifications/initialized'}], headers=mcp.headers())
	assert res.json() == [{'jsonrpc': '2.0', 'id': 1, 'result': {}}]


def test_needs_a_key_and_refuses_other_sites(client, api):
	res = client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'})
	assert res.status_code == 401 and res.headers['WWW-Authenticate'].startswith('Bearer')
	assert client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'},
		headers={'Authorization': 'Bearer wrong'}).status_code == 401
	# The grocy header works as well as Bearer
	assert Mcp(client, api.key, header='grocy').rpc('ping')['result'] == {}
	res = client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'},
		headers={'Authorization': f'Bearer {api.key}', 'Origin': 'https://evil.example'})
	assert res.status_code == 403
	res = client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'},
		headers={'Authorization': f'Bearer {api.key}', 'Origin': 'http://testserver'})
	assert res.status_code == 200
	assert client.post('/mcp', json={'jsonrpc': '2.0', 'id': 1, 'method': 'ping'},
		headers={'Authorization': f'Bearer {api.key}', 'MCP-Protocol-Version': '1999-01-01'}).status_code == 400
	assert client.get('/mcp').status_code == 405
	assert 'mcp' in api.get('/system/info')['server']['features']


def test_a_tool_given_unknown_or_missing_arguments_says_so(mcp):
	assert 'needs product' in mcp.call('use_stock', amount=1)['error']
	assert "doesn't take colour" in mcp.call('get_stock', colour='red')['error']
	assert mcp.call('use_stock', product=['Milk'], amount='lots')['error'] == 'product must be string; amount must be number'
	assert mcp.call('check_off_shopping_items', item_ids='3')['error'] == 'item_ids must be a list'
	assert mcp.call('get_expiring', days='3')['due_soon'] == []  # a number as text will do


# ------------------------------------------------------------------------------------------------ stock

def test_use_and_add_stock_by_name_and_undo(api, mcp, product):
	added = mcp.call('add_stock', product='milk', amount=3, best_before_date='2030-01-01')
	assert added['product'] == 'Milk' and added['added'] == '3 Pieces' and added['now_in_stock'] == '3 Pieces'
	stock = mcp.call('get_stock')['products']
	assert [(s['name'], s['amount'], s['due'], s['locations']) for s in stock] == [('Milk', 3, '2030-01-01', {'Fridge': 3})]
	assert mcp.call('get_stock', location='fridge')['location'] == 'Fridge'
	used = mcp.call('use_stock', product=str(product['id']), amount=1)
	assert used['used'] == '1 Piece' and used['now_in_stock'] == '2 Pieces'
	assert mcp.call('undo_stock_change', transaction_id=used['transaction_id']) == {'undone': used['transaction_id']}
	assert api.get(f"/stock/products/{product['id']}")['stock_amount'] == 3
	# Thrown out
	assert mcp.call('use_stock', product='Milk', amount=1, spoiled=True)['thrown_out'] == '1 Piece'
	# Too much is grocy's own refusal
	assert 'error' in mcp.call('use_stock', product='Milk', amount=50)


def test_names_that_match_several_or_none(api, mcp, product):
	loc, qu = product['location_id'], product['qu_id']
	for name in ('Oat Milk', 'Almond Milk'):
		api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
			'qu_id_consume': qu, 'qu_id_price': qu})
	# The whole name wins over names containing it
	assert mcp.call('add_stock', product='MILK', amount=1)['product'] == 'Milk'
	got = mcp.call('add_stock', product='mil', amount=1)['error']
	assert 'No product is called "mil", but 3 have it in their name' in got and 'Oat Milk (id' in got
	# Changes don't take part of a name, even one that's only in one ("egg" isn't Eggplant); reads do
	assert 'but 1 has it in its name: Oat Milk (id' in mcp.call('add_stock', product='oat', amount=1)['error']
	assert [p['name'] for p in mcp.call('find_products', query='oat')['products']] == ['Oat Milk']
	assert mcp.call('add_stock', product='Bread', amount=1)['error'] == 'No product is called "Bread"'
	# Two products may share a name: told apart by brand and id
	api.post('/objects/products', {'name': 'Milk', 'brand': 'Hood', 'location_id': loc, 'qu_id_purchase': qu,
		'qu_id_stock': qu, 'qu_id_consume': qu, 'qu_id_price': qu})
	got = mcp.call('use_stock', product='milk', amount=1)['error']
	assert got.startswith('2 products are called "milk"') and 'Milk (Hood) (id' in got
	found = mcp.call('find_products', query='milk')['products']
	assert [p['name'] for p in found][:2] == ['Milk', 'Milk'] and found[0]['in_stock'] in (0, 1)
	assert mcp.call('find_products', query='4006381333931')['products'][0]['id'] == product['id']


def test_expiring(api, mcp, product):
	api.post(f"/stock/products/{product['id']}/add", {'amount': 1, 'best_before_date': '2020-01-01'})
	got = mcp.call('get_expiring', days=3)
	assert [p['name'] for p in got['expired'] + got['overdue']] == ['Milk']
	assert got['below_minimum'][0]['name'] == 'Milk' and got['below_minimum'][0]['missing'] == 1


# ------------------------------------------------------------------------------------------------ shopping list

def test_shopping_list(api, mcp, product):
	got = mcp.call('add_to_shopping_list', item='milk', amount=2)
	assert got['added'] == 'Milk' and got['list'] == 'Shopping list'
	assert mcp.call('add_to_shopping_list', item='Milk')['amount'] == 1
	note = mcp.call('add_to_shopping_list', item='Paper towels')
	assert note['as_note'] is True
	items = mcp.call('get_shopping_list')['lists'][0]['items']
	assert [(i['item'], i['amount'], i['done']) for i in items] == [('Milk', '3 Pieces', False), ('Paper towels', '1', False)]
	# Part of a name asks, unless it's meant as a note
	assert 'as_note' in mcp.call('add_to_shopping_list', item='mil')['error']
	assert mcp.call('add_to_shopping_list', item='mil', as_note=True)['as_note'] is True
	mcp.call('check_off_shopping_items', item_ids=[items[0]['id']])
	assert [i['item'] for i in mcp.call('get_shopping_list', include_done=False)['lists'][0]['items']] == ['Paper towels', 'mil']
	mcp.call('remove_from_shopping_list', item_ids=[items[1]['id']])
	assert len(api.get('/objects/shopping_list')) == 2


# ------------------------------------------------------------------------------------------------ meal plan and recipes

def _recipe(api, product, name='Pancakes', amount=2):
	rid = api.post('/objects/recipes', {'name': name, 'base_servings': 4, 'type': 'normal',
		'description': '<ol><li>Mix</li><li>Fry</li></ol>'})['created_object_id']
	api.post('/objects/recipes_pos', {'recipe_id': rid, 'product_id': product['id'], 'amount': amount, 'qu_id': product['qu_id']})
	return rid


def test_recipes(api, mcp, product):
	rid = _recipe(api, product)
	found = mcp.call('find_recipes', query='pan')['recipes']
	assert found == [{'id': rid, 'name': 'Pancakes', 'servings': 4, 'can_make': False, 'missing_ingredients': 1}]
	assert mcp.call('find_recipes', can_make=True)['recipes'] == []
	recipe = mcp.call('get_recipe', recipe='Pancakes')
	assert recipe['steps'] == ['Mix', 'Fry']
	assert recipe['ingredients'][0]['product'] == 'Milk' and recipe['ingredients'][0]['amount'] == '2 Pieces'
	assert recipe['ingredients'][0]['enough_in_stock'] is False
	got = mcp.call('add_missing_ingredients_to_shopping_list', recipe='pancakes')
	assert got['added'] == ['2 Pieces Milk']
	api.post(f"/stock/products/{product['id']}/add", {'amount': 5})
	assert mcp.call('find_recipes', can_make=True)['recipes'][0]['name'] == 'Pancakes'


def test_meal_plan(api, mcp, product):
	rid = _recipe(api, product)
	api.post('/objects/meal_plan_sections', {'name': 'Dinner', 'sort_number': 2})
	got = mcp.call('plan_meal', day='2026-12-24', recipe='pancakes', section='dinner')
	assert got['planned'] == 'Pancakes' and got['section'] == 'Dinner'
	mcp.call('plan_meal', day='2026-12-25', note='Out for dinner')
	mcp.call('plan_meal', day='2026-12-25', product='Milk', amount=2)
	assert 'not both' in mcp.call('plan_meal', day='2026-12-25', recipe='Pancakes', product='Milk')['error']
	assert 'date' in mcp.call('plan_meal', day='Christmas', note='x')['error']
	plan = mcp.call('get_meal_plan', start='2026-12-24', days=2)
	assert [d['weekday'] for d in plan['days']] == ['Thursday', 'Friday']
	dinner = plan['days'][0]['meals'][0]
	assert dinner == {'id': got['entry_id'], 'section': 'Dinner', 'done': False, 'recipe': 'Pancakes', 'recipe_id': rid, 'servings': 4}
	assert plan['days'][1]['meals'][1]['amount'] == '2 Pieces'
	mcp.call('set_meal_done', entry_id=got['entry_id'])
	assert api.get(f"/objects/meal_plan/{got['entry_id']}")['done'] == 1


# ------------------------------------------------------------------------------------------------ chores and activity

def test_chores(api, mcp):
	api.post('/objects/chores', {'name': 'Take out trash', 'period_type': 'daily', 'period_interval': 1})
	chores = mcp.call('get_chores')['chores']
	assert chores[0]['name'] == 'Take out trash' and chores[0]['last_done'] is None
	assert 'Take out trash (id' in mcp.call('complete_chore', chore='trash')['error']
	assert mcp.call('get_recipe', recipe='nope')['error'] == 'No recipe is called "nope"'
	done = mcp.call('complete_chore', chore='take out TRASH')
	assert done['chore'] == 'Take out trash' and done['execution_id'] and done['next_due']
	assert mcp.call('get_chores')['chores'][0]['last_done'] is not None


def test_activity_names_the_key(api, client, mcp, product):
	mcp.call('add_stock', product='Milk', amount=1)
	items = [e for e in mcp.call('get_recent_activity', limit=10)['items'] if e['source'] == 'stock']
	assert items[0]['text'] == 'Added Milk' and items[0]['detail'] == '1 Piece · Fridge'


# ------------------------------------------------------------------------------------------------ who may

def test_the_keys_user_and_their_levels(api, client, product):
	uid, key = _user(api, client, 'sam')
	sam = Mcp(client, key)
	assert sam.call('add_stock', product='Milk', amount=1)['added'] == '1 Piece'
	# Activity says it was Sam, through the key named Claude
	items = Mcp(client, api.key).call('get_recent_activity', limit=10)['items']
	entry = [e for e in items if e['source'] == 'stock'][0]
	assert (entry['who'], entry['via']) == ('Sam', 'Claude')
	# View on stock: reads, no changes
	api.put(f'/admin/users/{uid}/modules', {'modules': {'stock': 'view', 'meal_plan': 'none'}}, expect=200)
	assert sam.call('get_stock')['products'][0]['name'] == 'Milk'
	assert 'error' in sam.call('use_stock', product='Milk', amount=1)
	# None on the meal plan: not even reads
	assert 'error' in sam.call('get_meal_plan')
