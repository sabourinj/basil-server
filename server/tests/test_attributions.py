"""/api/basil/attributions: the outside sources in use, and only those (services/attributions.py)."""

from test_web import session_api

DEFAULT_ORDER = ['openfoodfacts', 'openproductsfacts', 'upcitemdb']


def ids(api):
	return [a['id'] for a in api.get('/basil/attributions')['attributions']]


def lookup_field(api, entity, source):
	api.post('/objects/userentities', {'name': entity, 'caption': entity.title()})
	return api.post('/objects/userfields', {'entity': f'userentity-{entity}', 'name': 'code', 'caption': 'Code',
		'type': 'text-single-line', 'lookup': {'source': source, 'fill': {}}})['created_object_id']


def test_the_feature_is_listed(api):
	assert 'attributions' in api.get('/system/info')['server']['features']


def test_the_catalogs_that_are_on_are_credited_in_the_admins_order(client, api):
	# A new server asks all three
	assert ids(api) == DEFAULT_ORDER
	off = next(a for a in api.get('/basil/attributions')['attributions'] if a['id'] == 'openfoodfacts')
	assert off['who'] == 'Open Food Facts contributors' and 'ODbL' in off['license'] and off['url'].startswith('https://')
	session_api(client).put('/admin/settings', {'barcode_providers': [
		{'id': 'upcitemdb', 'on': True}, {'id': 'openfoodfacts', 'on': True}, {'id': 'openproductsfacts', 'on': False}]})
	assert ids(api) == ['upcitemdb', 'openfoodfacts']
	session_api(client).put('/admin/settings', {'barcode_lookup': False})
	assert ids(api) == []


def test_a_lookup_is_credited_only_while_a_field_uses_it(client, api):
	session_api(client).put('/admin/settings', {'barcode_lookup': False})
	assert ids(api) == []
	books = lookup_field(api, 'books', 'books')
	lookup_field(api, 'records', 'music')
	lookup_field(api, 'cars', 'vehicles')
	lookup_field(api, 'papers', 'papers')
	assert ids(api) == ['openlibrary', 'googlebooks', 'musicbrainz', 'coverartarchive', 'vpic', 'crossref']
	api.put(f'/objects/userfields/{books}', {'lookup': None})
	assert 'openlibrary' not in ids(api) and 'musicbrainz' in ids(api)


def test_a_products_lookup_adds_nothing_beyond_the_catalogs(client, api):
	lookup_field(api, 'things', 'products')
	assert ids(api) == DEFAULT_ORDER


def test_gemini_is_credited_while_the_server_has_a_key(api, config):
	assert 'gemini' not in ids(api)
	config.save_server_settings({'gemini_api_key': 'example-key'})
	assert ids(api)[-1] == 'gemini'


def test_movies_credit_tmdb_with_a_key_else_wikidata(api, config):
	lookup_field(api, 'films', 'movies')
	assert ids(api)[-1] == 'wikidata'
	config.save_server_settings({'tmdb_api_key': 'a' * 32})
	assert ids(api)[-1] == 'tmdb' and 'wikidata' not in ids(api)


def test_school_menu_services_are_credited_once_each(api, config):
	config.save_server_settings({'school_menus': [
		{'service': 'mealviewer', 'school': 'One'}, {'service': 'mealviewer', 'school': 'Two'},
		{'service': 'ical', 'school': 'https://example.com/menu.ics'}]})
	menus = [a for a in api.get('/basil/attributions')['attributions'] if a['id'].startswith('menus-')]
	assert [a['id'] for a in menus] == ['menus-mealviewer']
	assert menus[0]['who'].startswith('MealViewer')
