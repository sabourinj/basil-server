"""A custom field's barcode scan and lookup settings (migration 9012), and /api/basil/lookup."""

import json

import httpx
import pytest

from basil_server.services import field_lookup
from test_web import session_api

BOOK = {'ISBN:9780306406157': {
	'title': 'Thermal Physics', 'authors': [{'name': 'Ann Author'}, {'name': 'Bo Writer'}],
	'publishers': [{'name': 'Plenum'}], 'publish_date': 'March 1980', 'number_of_pages': 412,
	'cover': {'medium': 'https://covers.openlibrary.org/b/id/1-M.jpg', 'large': 'https://covers.openlibrary.org/b/id/1-L.jpg'}}}
GOOGLE = {'items': [{'volumeInfo': {'title': 'Only In Google', 'authors': ['Cy Gee'], 'publishedDate': '2004-05-01',
	'pageCount': 99, 'imageLinks': {'thumbnail': 'http://books.google.com/c.jpg'}}}]}
RELEASE = {'releases': [{'id': 'abc', 'title': 'Blue', 'date': '1971-06-22',
	'artist-credit': [{'name': 'Joni Mitchell', 'joinphrase': ''}],
	'label-info': [{'label': {'name': 'Reprise'}}], 'media': [{'format': 'CD'}, {'format': 'CD'}]}]}
VIN = {'Results': [{'Make': 'HONDA', 'Model': 'Civic', 'ModelYear': '2012', 'Trim': 'EX', 'BodyClass': 'Sedan/Saloon'}]}
# Open Library knows these but has no cover for the edition: the first's work has one, the others' don't
NO_COVER = {
	'9781524785024': ('Llama Llama Loses a Tooth', '/books/OL30584919M', '/works/OL22533870W', [-1, 10527519]),
	'9780131103627': ('The C Programming Language', '/books/OL2M', '/works/OL2W', []),
	'9780593135204': ('Project Hail Mary', '/books/OL3M', '/works/OL3W', []),
}
UPC = {'items': [{'title': 'Llama Llama Loses a Tooth (Paperback)', 'brand': '',
	'images': ['ftp://nope', 'https://covers.example.com/hail-mary.jpg']}]}
PAPER = {'message': {'title': ['A Result'], 'author': [{'given': 'Ada', 'family': 'Lovelace'}, {'name': 'The Group'}],
	'container-title': ['Journal of Things'], 'publisher': 'Pub Co', 'issued': {'date-parts': [[2019, 3]]}}}


@pytest.fixture
def databases(client):
	seen = []

	def handle(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		host, path, params = request.url.host, request.url.path, request.url.params
		if 'unreachable' in str(request.url) or params.get('bibkeys') == 'ISBN:0306406152':
			raise httpx.ConnectError('no route')
		if host == 'openlibrary.org' and path == '/api/books':
			isbn = params['bibkeys'].removeprefix('ISBN:')
			if isbn in NO_COVER:
				title, edition, _, _ = NO_COVER[isbn]
				return httpx.Response(200, json={params['bibkeys']: {'title': title, 'key': edition}})
			return httpx.Response(200, json=BOOK if params['bibkeys'] in BOOK else {})
		if host == 'openlibrary.org':
			for _, edition, work, covers in NO_COVER.values():
				if path == edition + '.json':
					return httpx.Response(200, json={'works': [{'key': work}]})
				if path == work + '.json':
					return httpx.Response(200, json={'covers': covers} if covers else {'title': 'x'})
			return httpx.Response(404)
		if host == 'www.googleapis.com':
			if params['q'] == 'isbn:9780131103627':
				return httpx.Response(200, json={'items': [{'volumeInfo': {'title': 'C', 'subtitle': 'Second Edition',
					'imageLinks': {'thumbnail': 'http://books.google.com/k-and-r.jpg'}}}]})
			return httpx.Response(200, json=GOOGLE if params['q'] == 'isbn:9780262033848' else {'totalItems': 0})
		if host == 'api.upcitemdb.com':
			return httpx.Response(200, json=UPC if params['upc'] == '9780593135204' else {'items': []})
		if host == 'musicbrainz.org':
			return httpx.Response(200, json=RELEASE if params['query'] == 'barcode:075992719925' else {'releases': []})
		if host == 'coverartarchive.org':
			return httpx.Response(200 if request.method == 'HEAD' else 405)
		if host == 'vpic.nhtsa.dot.gov':
			return httpx.Response(200, json=VIN if path.endswith('1HGCP2F31CA000000') else {'Results': [{'Make': ''}]})
		if host == 'api.crossref.org':
			return httpx.Response(200, json=PAPER) if path == '/works/10.1000/xyz123' else httpx.Response(404)
		if host in ('world.openfoodfacts.org', 'world.openproductsfacts.org') and not path.endswith('/111111.json'):
			return httpx.Response(200, json={'status': 0})
		if host == 'world.openfoodfacts.org':
			return httpx.Response(200, json={'status': 1, 'product': {'product_name': 'Oat Milk', 'brands': 'Oatly',
				'categories': 'Milks', 'image_url': 'https://images.openfoodfacts.org/o.jpg'}})
		return httpx.Response(500)

	client.app.state.catalog_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	return seen


def test_features_and_sources(api):
	features = api.get('/system/info')['server']['features']
	assert 'field_scan' in features and 'field_lookup' in features
	sources = {s['id']: s for s in api.get('/basil/lookup')['sources']}
	assert set(sources) == {'books', 'music', 'vehicles', 'products', 'papers', 'movies'}
	assert {'id': 'cover', 'name': 'Cover', 'type': 'image'} in sources['books']['attributes']
	assert sources['vehicles']['code'] == 'VIN'


def test_books_from_open_library(api, databases):
	hit = api.get('/basil/lookup/books/978-0-306-40615-7')
	assert hit == {'source': 'books', 'code': '9780306406157', 'found_in': 'Open Library', 'values': {
		'title': 'Thermal Physics', 'subtitle': '', 'authors': 'Ann Author, Bo Writer', 'publisher': 'Plenum',
		'year': '1980', 'pages': '412', 'cover': 'https://covers.openlibrary.org/b/id/1-L.jpg'}}


def test_books_fall_back_to_google(api, databases):
	hit = api.get('/basil/lookup/books/9780262033848')
	assert hit['found_in'] == 'Google Books'
	assert hit['values']['title'] == 'Only In Google' and hit['values']['year'] == '2004'
	assert hit['values']['cover'] == 'https://books.google.com/c.jpg'


def test_a_cover_found_stops_there(api, databases):
	api.get('/basil/lookup/books/9780306406157')
	assert [r.url.host for r in databases] == ['openlibrary.org']


def test_an_edition_without_a_cover_takes_its_works(api, databases):
	hit = api.get('/basil/lookup/books/9781524785024')
	assert hit['found_in'] == 'Open Library'
	assert hit['values']['title'] == 'Llama Llama Loses a Tooth'
	assert hit['values']['cover'] == 'https://covers.openlibrary.org/b/id/10527519-L.jpg'
	# Open Library had it: Google Books and the catalogs weren't asked
	assert {r.url.host for r in databases} == {'openlibrary.org'}


def test_google_books_fills_a_missing_cover(api, databases):
	hit = api.get('/basil/lookup/books/9780131103627')
	# Open Library's answer stands; Google Books only fills what it left empty
	assert hit['found_in'] == 'Open Library'
	assert hit['values']['title'] == 'The C Programming Language'
	assert hit['values']['subtitle'] == 'Second Edition'
	assert hit['values']['cover'] == 'https://books.google.com/k-and-r.jpg'
	assert 'api.upcitemdb.com' not in {r.url.host for r in databases}


def test_the_barcode_catalogs_fill_a_cover_last(api, databases):
	hit = api.get('/basil/lookup/books/9780593135204')
	assert hit['found_in'] == 'Open Library'
	assert hit['values']['title'] == 'Project Hail Mary'
	assert hit['values']['cover'] == 'https://covers.example.com/hail-mary.jpg'
	assert [r.url.params['upc'] for r in databases if r.url.host == 'api.upcitemdb.com'] == ['9780593135204']


def test_catalogs_turned_off_are_not_asked_for_covers(api, client, databases):
	session_api(client).put('/admin/settings', {'barcode_lookup': False})
	hit = api.get('/basil/lookup/books/9780593135204')
	assert hit['values']['title'] == 'Project Hail Mary' and hit['values']['cover'] == ''
	assert 'api.upcitemdb.com' not in {r.url.host for r in databases}


def test_isbn13_is_the_books_barcode():
	assert field_lookup.isbn13('0306406152') == '9780306406157'
	assert field_lookup.isbn13('080442957X') == '9780804429573'
	assert field_lookup.isbn13('9780306406157') == '9780306406157'


def test_isbn_check_digits():
	assert field_lookup.clean_isbn('0-306-40615-2') == '0306406152'
	assert field_lookup.clean_isbn('080442957x') == '080442957X'
	assert field_lookup.clean_isbn('9780306406157') == '9780306406157'
	assert field_lookup.clean_isbn('9780306406158') is None
	assert field_lookup.clean_isbn('0306406153') is None
	assert field_lookup.clean_isbn('12345') is None


def test_bad_codes_and_misses(api, databases):
	r = api._call('GET', '/basil/lookup/books/9780306406158')
	assert r.status_code == 400 and 'ISBN' in r.json()['error_message']
	r = api._call('GET', '/basil/lookup/vehicles/1HGCP2F31CA00000O')
	assert r.status_code == 400
	r = api._call('GET', '/basil/lookup/books/9781861972712')
	assert r.status_code == 404 and 'No match' in r.json()['error_message']
	r = api._call('GET', '/basil/lookup/comics/123456')
	assert r.status_code == 404


def test_one_database_unreachable_is_a_miss_all_is_502(api, databases):
	# Open Library unreachable, Google Books has nothing: a miss, not an outage
	r = api._call('GET', '/basil/lookup/books/0306406152')
	assert r.status_code == 404
	r = api._call('GET', '/basil/lookup/papers/10.1000/unreachable')
	assert r.status_code == 502 and 'Crossref' in r.json()['error_message']


def test_music_vehicles_papers_products(api, databases):
	music = api.get('/basil/lookup/music/075992719925')['values']
	assert music == {'title': 'Blue', 'artist': 'Joni Mitchell', 'year': '1971', 'label': 'Reprise', 'format': 'CD',
		'cover': 'https://coverartarchive.org/release/abc/front-500'}
	car = api.get('/basil/lookup/vehicles/1hgcp2f31ca000000')
	assert car['code'] == '1HGCP2F31CA000000'
	assert car['values'] == {'make': 'Honda', 'model': 'Civic', 'year': '2012', 'trim': 'EX', 'body': 'Sedan/Saloon'}
	paper = api.get('/basil/lookup/papers/https://doi.org/10.1000/xyz123')
	assert paper['code'] == '10.1000/xyz123'
	assert paper['values'] == {'title': 'A Result', 'authors': 'Ada Lovelace, The Group', 'journal': 'Journal of Things',
		'publisher': 'Pub Co', 'year': '2019'}
	product = api.get('/basil/lookup/products/111111')
	assert product['found_in'] == 'Open Food Facts'
	assert product['values'] == {'name': 'Oat Milk', 'brand': 'Oatly', 'category': 'Milks',
		'picture': 'https://images.openfoodfacts.org/o.jpg'}


def test_a_field_keeps_its_scan_and_lookup_settings(api):
	api.post('/objects/userentities', {'name': 'books', 'caption': 'Books'})
	fid = api.post('/objects/userfields', {'entity': 'userentity-books', 'name': 'isbn', 'caption': 'ISBN',
		'type': 'text-single-line', 'scan_barcode': True,
		'lookup': {'source': 'books', 'fill': {'title': 'title', 'authors': ' author ', 'cover': ''}}})['created_object_id']
	f = api.get(f'/objects/userfields/{fid}')
	assert f['scan_barcode'] == 1
	assert json.loads(f['lookup']) == {'source': 'books', 'fill': {'title': 'title', 'authors': 'author'}}
	api.put(f'/objects/userfields/{fid}', {'lookup': None, 'scan_barcode': 0})
	f = api.get(f'/objects/userfields/{fid}')
	assert f['scan_barcode'] == 0 and f['lookup'] is None
	# A field made without them, as grocy clients do
	plain = api.post('/objects/userfields', {'entity': 'userentity-books', 'name': 'notes', 'caption': 'Notes',
		'type': 'text-single-line'})['created_object_id']
	f = api.get(f'/objects/userfields/{plain}')
	assert f['scan_barcode'] == 0 and f['lookup'] is None


@pytest.mark.parametrize('bad', [{'source': 'comics'}, {'source': 'books', 'fill': {'isbn': 'x'}}, 'not json',
	{'source': 'books', 'fill': {'title': 3}}])
def test_a_bad_lookup_setting_is_refused(api, bad):
	r = api._call('POST', '/objects/userfields', json={'entity': 'products', 'name': 'x',
		'caption': 'X', 'type': 'text-single-line', 'lookup': bad})
	assert r.status_code == 400
