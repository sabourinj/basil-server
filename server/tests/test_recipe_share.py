"""Recipes shared as public links (migration 9043, services/recipe_shares.py, sabourinj/Basil#36)."""

import base64
import io
import uuid

import pytest

from basil_server.config import Config
from conftest import Api


@pytest.fixture
def units(api):
	out = {u['name']: u['id'] for u in api.get('/objects/quantity_units')}
	for name, plural in (('Gram', 'Grams'), ('Bag', 'Bags')):
		if name not in out:
			out[name] = api.post('/objects/quantity_units', {'name': name, 'name_plural': plural})['created_object_id']
	return out


@pytest.fixture
def recipe(api, units):
	"""Pancakes for 2: flour kept in Bags and given in grams (1 Bag = 1000 g), an egg, salt "a pinch", and a
	secret stock of flour on the shelf, so the card can be checked for what it must not show."""
	loc = api.get('/objects/locations')[0]['id']

	def product(name, qu):
		return api.post('/objects/products', {'name': name, 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
			'qu_id_consume': qu, 'qu_id_price': qu})['created_object_id']

	flour = product('Flour', units['Bag'])
	api.post('/objects/quantity_unit_conversions', {'from_qu_id': units['Bag'], 'to_qu_id': units['Gram'], 'factor': 1000, 'product_id': flour})
	egg = product('Egg', units['Bag'])
	salt = product('Salt', units['Bag'])
	api.post(f'/stock/products/{flour}/add', {'amount': 7, 'price': 3.21})
	rid = api.post('/objects/recipes', {'name': 'Pancakes', 'base_servings': 2, 'desired_servings': 6, 'type': 'normal'})['created_object_id']
	# Amounts are stored in the stock unit: 0.25 Bag of flour is 250 g
	api.post('/objects/recipes_pos', {'recipe_id': rid, 'product_id': flour, 'amount': 0.25, 'qu_id': units['Gram'], 'ingredient_group': 'Batter'})
	api.post('/objects/recipes_pos', {'recipe_id': rid, 'product_id': egg, 'amount': 2, 'qu_id': units['Bag'], 'note': 'large'})
	api.post('/objects/recipes_pos', {'recipe_id': rid, 'product_id': salt, 'amount': 1, 'qu_id': units['Bag'], 'variable_amount': 'a pinch'})
	api.put(f'/basil/recipes/{rid}/steps', {'steps': ['Whisk everything.', 'Fry in butter.']}, expect=200)
	api.post('/objects/recipes', {'name': 'Secret stew', 'base_servings': 4, 'type': 'normal'})
	return rid


def anonymous(client, path, expect=200):
	res = client.get(path)
	assert res.status_code == expect, f'{path} -> {res.status_code}: {res.text}'
	return res


# ------------------------------------------------------------------ sharing and stopping

def test_a_recipe_starts_unshared(api, recipe):
	assert api.get(f'/basil/recipes/{recipe}/share') == {'shared': False, 'token': None, 'path': None, 'url': None}


def test_share_gives_an_unguessable_link_and_the_same_one_again(api, recipe):
	first = api.put(f'/basil/recipes/{recipe}/share', expect=200)
	assert first['shared'] is True
	assert uuid.UUID(first['token']).version == 4
	assert first['path'] == '/share/' + first['token']
	assert first['url'] is None  # the server has no public address yet
	assert api.put(f'/basil/recipes/{recipe}/share', expect=200) == first
	assert api.get(f'/basil/recipes/{recipe}/share') == first


def test_the_link_is_at_the_public_address(api, recipe, config):
	Config(config.data_dir).save_server_settings({'public_url': 'https://basil.example.org/'})
	share = api.put(f'/basil/recipes/{recipe}/share', expect=200)
	assert share['url'] == 'https://basil.example.org/share/' + share['token']


def test_stopping_revokes_the_link_and_sharing_again_makes_a_new_one(api, client, recipe):
	old = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	anonymous(client, f'/api/basil/shared/{old}')
	assert api.delete(f'/basil/recipes/{recipe}/share', expect=200)['shared'] is False
	anonymous(client, f'/api/basil/shared/{old}', 404)
	anonymous(client, f'/api/basil/shared/{old}/picture', 404)
	assert anonymous(client, f'/share/{old}', 404).headers['content-type'].startswith('text/html')
	new = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	assert new != old
	anonymous(client, f'/api/basil/shared/{old}', 404)
	anonymous(client, f'/api/basil/shared/{new}')


def test_a_deleted_recipe_takes_its_link_and_a_copy_is_unshared(api, client, recipe):
	token = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	copy = api.post(f'/recipes/{recipe}/copy')['created_object_id']
	assert api.get(f'/basil/recipes/{copy}/share')['shared'] is False
	api.delete(f'/objects/recipes/{recipe}')
	anonymous(client, f'/api/basil/shared/{token}', 404)
	api.get(f'/basil/recipes/{recipe}/share', expect=404)


def test_only_a_recipe_can_be_shared(api):
	api.put('/basil/recipes/99999/share', expect=404)
	day = api.post('/objects/recipes', {'name': '2027-01-01', 'type': 'mealplan-day'})['created_object_id']
	api.put(f'/basil/recipes/{day}/share', expect=404)


def test_sharing_needs_edit_on_recipes_and_a_key(api, client, recipe):
	assert client.put(f'/api/basil/recipes/{recipe}/share').status_code == 401
	assert client.get(f'/api/basil/recipes/{recipe}/share').status_code == 401
	api.post('/users', {'username': 'sam', 'password': 'samsamsam', 'first_name': 'Sam'}, expect=204)
	uid = [u for u in api.get('/users') if u['username'] == 'sam'][0]['id']
	sam = Api(client, api.post('/admin/api-keys', {'user_id': uid, 'description': 'test'})['api_key'])
	api.put(f'/admin/users/{uid}/modules', {'modules': {'recipes': 'view'}}, expect=200)
	assert sam.get(f'/basil/recipes/{recipe}/share')['shared'] is False  # View sees whether it's shared
	sam.put(f'/basil/recipes/{recipe}/share', expect=403)
	api.put(f'/basil/recipes/{recipe}/share', expect=200)
	sam.delete(f'/basil/recipes/{recipe}/share', expect=403)
	api.put(f'/admin/users/{uid}/modules', {'modules': {'recipes': 'edit'}}, expect=200)
	assert sam.delete(f'/basil/recipes/{recipe}/share', expect=200)['shared'] is False
	api.put(f'/admin/users/{uid}/modules', {'modules': {'recipes': 'none'}}, expect=200)
	sam.get(f'/basil/recipes/{recipe}/share', expect=403)


# ------------------------------------------------------------------ the public card

def test_the_card_needs_no_key_and_shows_only_the_recipe(api, client, recipe):
	token = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	res = anonymous(client, f'/api/basil/shared/{token}')
	assert res.headers['cache-control'] == 'no-cache'
	assert res.headers['referrer-policy'] == 'no-referrer'
	card = res.json()
	assert set(card) == {'name', 'servings', 'picture', 'ingredients', 'steps'}
	assert card['name'] == 'Pancakes' and card['servings'] == 2 and card['picture'] is False
	assert card['steps'] == ['Whisk everything.', 'Fry in butter.']
	by_name = {x['name']: x for x in card['ingredients']}
	assert [x['name'] for x in card['ingredients']] == ['Flour', 'Egg', 'Salt']
	assert by_name['Flour'] == {'name': 'Flour', 'amount': 250, 'unit': 'Gram', 'unit_plural': 'Grams', 'amount_text': None,
		'note': None, 'group': 'Batter'}
	assert by_name['Egg']['amount'] == 2 and by_name['Egg']['unit'] == 'Bag' and by_name['Egg']['note'] == 'large'
	assert by_name['Salt']['amount_text'] == 'a pinch'
	# Nothing else of the household's: no stock, prices, ids, users, keys or other recipes
	text = res.text
	for leak in ('Secret stew', '3.21', 'stock', 'product_id', 'recipe_id', '"id"', 'admin', 'desired', api.key):
		assert leak not in text, leak


def test_a_wrong_token_is_not_found(client):
	for token in (str(uuid.uuid4()), 'not-a-uuid', "1' OR '1'='1"):
		anonymous(client, f'/api/basil/shared/{token}', 404)
		anonymous(client, f'/share/{token}', 404)


def test_the_token_opens_nothing_else(api, client, recipe):
	token = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	for path in ('/api/objects/recipes', '/api/stock', f'/api/basil/recipes/{recipe}/steps', '/api/users'):
		assert client.get(path, headers={'GROCY-API-KEY': token}).status_code == 401
		assert client.get(f'{path}?GROCY-API-KEY={token}').status_code == 401


def test_the_token_is_not_in_the_recipe_rows(api, recipe):
	token = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	assert token not in str(api.get(f'/objects/recipes/{recipe}'))


def test_the_picture_is_shared_too(api, client, recipe):
	png = _png()
	api.put('/files/recipepictures/' + base64.b64encode(b'pancakes.png').decode(), content=png,
		headers={'Content-Type': 'application/octet-stream'})
	api.put(f'/objects/recipes/{recipe}', {'picture_file_name': 'pancakes.png'})
	token = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	assert anonymous(client, f'/api/basil/shared/{token}').json()['picture'] is True
	res = anonymous(client, f'/api/basil/shared/{token}/picture')
	assert res.content == png and res.headers['content-type'] == 'image/png'
	assert anonymous(client, f'/api/basil/shared/{token}/picture?size=64').headers['content-type'] == 'image/png'


def test_no_picture_is_not_found(api, client, recipe):
	token = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	anonymous(client, f'/api/basil/shared/{token}/picture', 404)


def _png() -> bytes:
	from PIL import Image
	out = io.BytesIO()
	Image.new('RGB', (200, 120), (93, 58, 80)).save(out, 'PNG')
	return out.getvalue()


# ------------------------------------------------------------------ the page

def test_the_page_is_served_without_a_sign_in(api, client, recipe):
	token = api.put(f'/basil/recipes/{recipe}/share', expect=200)['token']
	page = anonymous(client, f'/share/{token}')
	assert page.headers['content-type'].startswith('text/html')
	assert page.headers['referrer-policy'] == 'no-referrer'
	assert page.headers['x-robots-tag'] == 'noindex'
	# Relative URLs, so it works behind a proxy's path; the recipe itself comes from the API, not the page
	assert "'../api/basil/shared/'" in page.text and "'/api/" not in page.text
	assert 'Pancakes' not in page.text
	# Basil's site, not its GitHub repository
	assert 'Made with' in page.text and "'https://sabourinj.github.io/Basil/'" in page.text
	assert 'github.com/sabourinj' not in page.text
	# Cooking mode shows the recipe's picture, as Basil Web's does
	assert "'/picture?size=1200'" in page.text and 'cook-pic' in page.text
	assert 'window.print()' in page.text
	# The fonts and the sprig it uses are public too
	anonymous(client, '/logo.png')
	anonymous(client, '/assets/fonts/PlusJakartaSans.ttf')


def test_the_feature_is_listed(api):
	assert 'recipe_share' in api.get('/system/info')['server']['features']
