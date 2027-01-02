"""The movies lookup (services/field_lookup.py): a disc's barcode through the barcode catalogs to TMDB (with
the admin's key) or Wikidata, or a typed title. Every database is mocked."""

import json

import httpx
import pytest

from basil_server.services import field_lookup
from test_web import session_api

KEY = '0123456789abcdef0123456789abcdef'
TOKEN = 'eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiJ4In0.c2lnbmF0dXJl'
MATRIX_DISC = '0883929039159'
UNKNOWN_DISC = '0012345678905'
UPC = {MATRIX_DISC: {'title': 'The Matrix [10th Anniversary] [Includes Digital Copy] [Blu-ray] [1999]',
	'brand': 'Warner Bros.', 'images': ['https://img.upcitemdb.example/matrix.jpg']}}
# A remake with the same name comes first: only the year tells them apart
TMDB_SEARCH = {'results': [
	{'id': 624860, 'title': 'The Matrix Resurrections', 'release_date': '2021-12-16'},
	{'id': 111, 'title': 'The Matrix', 'release_date': '2031-05-01'},
	{'id': 603, 'title': 'The Matrix', 'release_date': '1999-03-31'},
]}
TMDB_MOVIE = {'id': 603, 'title': 'The Matrix', 'release_date': '1999-03-31', 'runtime': 136,
	'genres': [{'name': 'Action'}, {'name': 'Science Fiction'}], 'poster_path': '/f89U3ADr1oiB1s9GkdPOEpXUk5H.jpg',
	'production_companies': [{'name': 'Village Roadshow Pictures'}], 'imdb_id': 'tt0133093',
	'credits': {'cast': [{'name': n, 'order': i} for i, n in enumerate(
		['Keanu Reeves', 'Laurence Fishburne', 'Carrie-Anne Moss', 'Hugo Weaving', 'Joe Pantoliano', 'Marcus Chong'])][::-1],
		'crew': [{'name': 'Lana Wachowski', 'job': 'Director'}, {'name': 'Joel Silver', 'job': 'Producer'},
			{'name': 'Lilly Wachowski', 'job': 'Director'}]}}


def _item(label, p31=(), date=None, **claims):
	out = {'labels': {'en': {'value': label}}, 'claims': {}}
	if p31:
		out['claims']['P31'] = [{'mainsnak': {'datavalue': {'value': {'id': q}}}} for q in p31]
	if date:
		out['claims']['P577'] = [{'mainsnak': {'datavalue': {'value': {'time': f'+{date}T00:00:00Z'}}}}]
	for prop, values in claims.items():
		out['claims'][prop] = [{'mainsnak': {'datavalue': {'value': v}}} for v in values]
	return out


WIKIDATA_SEARCH = [
	{'id': 'Q2', 'label': 'The Matrix', 'description': 'media franchise'},
	{'id': 'Q83495', 'label': 'The Matrix', 'description': '1999 American science fiction action film'},
]
WIKIDATA_ITEMS = {
	'Q2': _item('The Matrix', p31=['Q196600']),
	'Q83495': _item('The Matrix', p31=['Q11424'], date='1999-03-31',
		P57=[{'id': 'Q9544977'}, {'id': 'Q9545711'}], P161=[{'id': f'Q{i}'} for i in range(100, 107)],
		P136=[{'id': 'Q471839'}], P272=[{'id': 'Q1153034'}], P345=['tt0133093'],
		P2047=[{'amount': '+136', 'unit': 'http://www.wikidata.org/entity/Q7727'}]),
}
WIKIDATA_LABELS = {'Q9544977': 'Lana Wachowski', 'Q9545711': 'Lilly Wachowski', 'Q471839': 'science fiction film',
	'Q1153034': 'Village Roadshow Pictures', **{f'Q{i}': f'Actor {i}' for i in range(100, 107)}}


class Seen(list):
	"""The requests made, and switches to take TMDB or Wikidata down."""

	def __init__(self):
		super().__init__()
		self.state = {'tmdb': 'up', 'wikidata': 'up'}
		self.requests = self


@pytest.fixture
def db(client):
	seen = Seen()
	state = seen.state

	def handle(request: httpx.Request) -> httpx.Response:
		seen.append(request)
		host, path, params = request.url.host, request.url.path, request.url.params
		if host in ('world.openfoodfacts.org', 'world.openproductsfacts.org'):
			return httpx.Response(200, json={'status': 0})
		if host == 'api.upcitemdb.com':
			return httpx.Response(200, json={'items': [UPC[params['upc']]] if params['upc'] in UPC else []})
		if host == 'api.themoviedb.org':
			if state['tmdb'] == 'down':
				raise httpx.ConnectError('no route')
			given = params.get('api_key') or request.headers.get('authorization', '').removeprefix('Bearer ')
			if given not in (KEY, TOKEN):
				return httpx.Response(401, json={'status_code': 7})
			if path == '/3/search/movie':
				return httpx.Response(200, json=TMDB_SEARCH if params['query'] == 'The Matrix' else {'results': []})
			if path == '/3/movie/603' and params.get('append_to_response') == 'credits':
				return httpx.Response(200, json=TMDB_MOVIE)
			if path == '/3/movie/111':
				return httpx.Response(200, json={'id': 111, 'title': 'The Matrix', 'release_date': '2031-05-01'})
			return httpx.Response(404)
		if host == 'www.wikidata.org':
			if state['wikidata'] == 'down':
				raise httpx.ConnectError('no route')
			if params['action'] == 'wbsearchentities':
				return httpx.Response(200, json={'search': WIKIDATA_SEARCH if params['search'] == 'The Matrix' else []})
			ids = params['ids'].split('|')
			if params['props'] == 'labels':
				return httpx.Response(200, json={'entities': {q: {'labels': {'en': {'value': WIKIDATA_LABELS[q]}}} for q in ids}})
			return httpx.Response(200, json={'entities': {q: WIKIDATA_ITEMS[q] for q in ids if q in WIKIDATA_ITEMS}})
		return httpx.Response(500)

	client.app.state.catalog_http_client = httpx.Client(transport=httpx.MockTransport(handle))
	return seen


@pytest.fixture
def tmdb(client):
	session_api(client).put('/admin/settings', {'tmdb_api_key': KEY})


def hosts(db):
	return [r.url.host for r in db.requests]


def test_movies_is_offered(api):
	sources = {s['id']: s for s in api.get('/basil/lookup')['sources']}
	movies = sources['movies']
	assert movies['code'] == 'Barcode or title'
	assert [a['id'] for a in movies['attributes']] == ['title', 'year', 'format', 'director', 'cast', 'runtime', 'genre',
		'studio', 'cover', 'imdb_id', 'imdb']
	assert {'id': 'cover', 'name': 'Cover', 'type': 'image'} in movies['attributes']


def test_title_cleanup_keeps_the_format_and_year():
	clean = field_lookup.clean_movie_title
	assert clean('The Matrix [10th Anniversary] [Includes Digital Copy] [Blu-ray] [1999]') == ('The Matrix', 'Blu-ray', '1999')
	assert clean('Alien (40th Anniversary Edition) (4K Ultra HD + Blu-ray + Digital)') == ('Alien', '4K Ultra HD', '')
	assert clean('Avatar - Blu-ray 3D (2009)') == ('Avatar', 'Blu-ray 3D', '2009')
	assert clean('Casablanca Special Edition DVD') == ('Casablanca', 'DVD', '')
	assert clean('Blade Runner: The Final Cut [HD DVD]') == ('Blade Runner: The Final Cut', 'HD DVD', '')
	assert clean("Jaws Collector's Edition Widescreen") == ('Jaws', '', '')
	# A year in the name isn't the release year
	assert clean('1917 [Blu-ray]') == ('1917', 'Blu-ray', '')
	assert clean('2001: A Space Odyssey (1968)') == ('2001: A Space Odyssey', '', '1968')


def test_barcode_through_upcitemdb_to_tmdb(api, db, tmdb):
	hit = api.get(f'/basil/lookup/movies/{MATRIX_DISC}')
	assert hit['code'] == MATRIX_DISC
	assert hit['found_in'] == 'UPCitemdb and TMDB'
	assert hit['values'] == {
		'title': 'The Matrix', 'year': '1999', 'format': 'Blu-ray', 'director': 'Lana Wachowski, Lilly Wachowski',
		'cast': 'Keanu Reeves, Laurence Fishburne, Carrie-Anne Moss, Hugo Weaving, Joe Pantoliano', 'runtime': '136',
		'genre': 'Action, Science Fiction', 'studio': 'Warner Bros.',
		'cover': 'https://image.tmdb.org/t/p/w500/f89U3ADr1oiB1s9GkdPOEpXUk5H.jpg',
		'imdb_id': 'tt0133093', 'imdb': 'https://www.imdb.com/title/tt0133093/'}
	# TMDB's terms: its logo and notice go with its data
	assert hit['attribution']['name'] == 'TMDB'
	assert 'not endorsed or certified by TMDB' in hit['attribution']['notice']
	assert hit['attribution']['logo'].startswith('https://www.themoviedb.org/')
	# The cleaned-up title went to TMDB, with the key as a parameter; Wikidata wasn't asked
	search = next(r for r in db.requests if r.url.path == '/3/search/movie')
	assert search.url.params['query'] == 'The Matrix' and search.url.params['api_key'] == KEY
	assert 'www.wikidata.org' not in hosts(db)


def test_a_read_access_token_goes_in_a_header(api, client, db):
	session_api(client).put('/admin/settings', {'tmdb_api_key': TOKEN})
	assert api.get(f'/basil/lookup/movies/{MATRIX_DISC}')['found_in'] == 'UPCitemdb and TMDB'
	search = next(r for r in db.requests if r.url.path == '/3/search/movie')
	assert search.headers['authorization'] == f'Bearer {TOKEN}' and 'api_key' not in search.url.params


def test_without_a_key_wikidata(api, db):
	hit = api.get(f'/basil/lookup/movies/{MATRIX_DISC}')
	assert hit['found_in'] == 'UPCitemdb and Wikidata'
	assert 'attribution' not in hit
	assert hit['values'] == {
		'title': 'The Matrix', 'year': '1999', 'format': 'Blu-ray', 'director': 'Lana Wachowski, Lilly Wachowski',
		'cast': 'Actor 100, Actor 101, Actor 102, Actor 103, Actor 104', 'runtime': '136', 'genre': 'science fiction film',
		# No poster in Wikidata: the disc's own photo
		'studio': 'Warner Bros.', 'cover': 'https://img.upcitemdb.example/matrix.jpg',
		'imdb_id': 'tt0133093', 'imdb': 'https://www.imdb.com/title/tt0133093/'}
	assert 'api.themoviedb.org' not in hosts(db)


def test_tmdb_unreachable_falls_back_to_wikidata(api, db, tmdb):
	db.state['tmdb'] = 'down'
	hit = api.get('/basil/lookup/movies/The Matrix (1999)')
	assert hit['found_in'] == 'Wikidata' and 'attribution' not in hit


def test_a_typed_title(api, db, tmdb):
	hit = api.get('/basil/lookup/movies/The Matrix (1999)')
	assert hit['code'] == 'The Matrix (1999)'
	assert hit['found_in'] == 'TMDB'
	assert hit['values']['title'] == 'The Matrix' and hit['values']['year'] == '1999'
	# No catalog: the studio is TMDB's, and the barcode catalogs weren't asked
	assert hit['values']['studio'] == 'Village Roadshow Pictures' and hit['values']['format'] == ''
	assert not {'api.upcitemdb.com', 'world.openfoodfacts.org'} & set(hosts(db))


def test_the_year_picks_the_film(api, db, tmdb):
	# Without a year, the same title first: the remake
	assert api.get('/basil/lookup/movies/The Matrix')['values']['year'] == '2031'
	# A year a film opened a year apart still matches
	assert api.get('/basil/lookup/movies/The Matrix [2000]')['values']['year'] == '1999'
	# No film that year in TMDB, nor in Wikidata: not found
	r = api._call('GET', '/basil/lookup/movies/The Matrix (1985)')
	assert r.status_code == 404


def test_wikidata_takes_films_only(api, db):
	db.state['tmdb'] = 'down'
	hit = api.get('/basil/lookup/movies/The Matrix')
	# The franchise came first in the search, but isn't a film
	assert hit['values']['imdb_id'] == 'tt0133093'


def test_not_found(api, db, tmdb):
	r = api._call('GET', f'/basil/lookup/movies/{UNKNOWN_DISC}')
	assert r.status_code == 404
	# The catalogs didn't know it: no movie database was asked
	assert not {'api.themoviedb.org', 'www.wikidata.org'} & set(hosts(db))
	r = api._call('GET', '/basil/lookup/movies/No Such Film Anywhere')
	assert r.status_code == 404


def test_a_disc_the_movie_databases_miss_keeps_the_catalogs_title(api, db, tmdb):
	UPC['0000000000017'] = {'title': 'Home Movies Vol. 2 [DVD] [2004]', 'brand': 'Indie', 'images': []}
	try:
		hit = api.get('/basil/lookup/movies/0000000000017')
	finally:
		del UPC['0000000000017']
	assert hit['found_in'] == 'UPCitemdb' and 'attribution' not in hit
	assert hit['values']['title'] == 'Home Movies Vol. 2'
	assert (hit['values']['format'], hit['values']['year'], hit['values']['studio']) == ('DVD', '2004', 'Indie')


def test_no_movie_database_reachable_is_502(api, db):
	db.state['wikidata'] = 'down'
	r = api._call('GET', '/basil/lookup/movies/The Matrix')
	assert r.status_code == 502


def test_a_barcode_with_every_catalog_off(api, client, db):
	session_api(client).put('/admin/settings', {'barcode_lookup': False})
	r = api._call('GET', f'/basil/lookup/movies/{MATRIX_DISC}')
	assert r.status_code == 400 and 'title' in r.json()['error_message']
	# Movies stay offered: a typed title still works
	assert 'movies' in {s['id'] for s in api.get('/basil/lookup')['sources']}
	assert api.get('/basil/lookup/movies/The Matrix (1999)')['found_in'] == 'Wikidata'


def test_the_key_is_never_returned(api, client, db, tmdb):
	admin = session_api(client)
	status = admin.get('/admin/tmdb')
	assert status['configured'] is True and status['source'] == 'settings' and status['hint'] == '…' + KEY[-4:]
	assert status['attribution']['name'] == 'TMDB'
	info = api.get('/system/info')
	assert 'tmdb' in info['server']['features']
	everything = [status, info, admin.get('/admin/me'), api.get('/basil/lookup'),
		api.get(f'/basil/lookup/movies/{MATRIX_DISC}')]
	assert KEY not in json.dumps(everything)


def test_the_key_is_checked_and_can_be_removed(client, api):
	admin = session_api(client)
	r = admin._call('PUT', '/admin/settings', {'tmdb_api_key': 'not a key'})
	assert r.status_code == 400
	admin.put('/admin/settings', {'tmdb_api_key': KEY})
	admin.put('/admin/settings', {'tmdb_api_key': ''})
	assert admin.get('/admin/tmdb')['configured'] is False
	assert 'tmdb' not in api.get('/system/info')['server']['features']

