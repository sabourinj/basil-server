"""Looking up a code typed or scanned into a custom field in a public database, to fill the entity's other
fields (userfields.lookup, migration 9012). Every source is free and needs no account (TMDB, for movies,
takes a free key of the admin's own, and without one movies use Wikidata):

	books     ISBN-10 or ISBN-13   Open Library, then Google Books; a cover from the book's other editions on
	                               Open Library, or else the barcode catalogs, when its own has none
	music     CD or vinyl barcode  MusicBrainz, with the cover from the Cover Art Archive
	vehicles  VIN                  NHTSA's vPIC (vehicles sold in North America decode best)
	products  UPC or EAN           the server's barcode catalogs, in the admin's order (services/catalogs.py)
	papers    DOI                  Crossref
	movies    disc barcode, or     the barcode catalogs for the product title (UPCitemdb knows discs best), cleaned
	          a typed title        up to the film's title, format and year; then TMDB when the admin saved a
	                               tmdb_api_key, else Wikidata. Cover: TMDB's poster, else the catalog's photo

A source's first database that knows the code answers; what it leaves empty (a book with no cover) is filled
from the next ones, which are asked only while a picture is missing.

Each source answers with the same attribute ids every time, listed in SOURCES; an "image" attribute is a
picture's address, for a picture or file field. A field's lookup setting maps attribute ids to the names of
the entity's fields: {"source": "books", "fill": {"title": "title", "authors": "author"}}.

Only the code is sent to the database (for movies, the catalogs' title and its year go to the movie database).
A result built on TMDB's data carries an "attribution" (its logo and notice), which TMDB's terms require
the apps to show.
"""

from __future__ import annotations

import json
import re

import httpx

from ..errors import GrocyError
from . import catalogs

TIMEOUT = 10


def _attrs(*items):
	return [{'id': i, 'name': n, 'type': t} for i, n, t in items]


SOURCES = {
	'books': {'name': 'Books', 'code': 'ISBN', 'hint': 'ISBN-10 or ISBN-13, from the barcode on the back',
		'attributes': _attrs(('title', 'Title', 'text'), ('subtitle', 'Subtitle', 'text'), ('authors', 'Authors', 'text'),
			('publisher', 'Publisher', 'text'), ('year', 'Year', 'number'), ('pages', 'Pages', 'number'),
			('cover', 'Cover', 'image'))},
	'music': {'name': 'Music', 'code': 'Barcode', 'hint': 'The barcode on a CD, record or cassette',
		'attributes': _attrs(('title', 'Album', 'text'), ('artist', 'Artist', 'text'), ('year', 'Year', 'number'),
			('label', 'Label', 'text'), ('format', 'Format', 'text'), ('cover', 'Cover', 'image'))},
	'vehicles': {'name': 'Vehicles', 'code': 'VIN', 'hint': 'The 17-character vehicle identification number',
		'attributes': _attrs(('make', 'Make', 'text'), ('model', 'Model', 'text'), ('year', 'Year', 'number'),
			('trim', 'Trim', 'text'), ('body', 'Body style', 'text'))},
	'products': {'name': 'Products', 'code': 'Barcode', 'hint': 'A UPC or EAN barcode, from the catalogs under '
		'Product lookup on the admin page',
		'attributes': _attrs(('name', 'Name', 'text'), ('brand', 'Brand', 'text'), ('category', 'Category', 'text'),
			('picture', 'Picture', 'image'))},
	'movies': {'name': 'Movies', 'code': 'Barcode or title', 'hint': "The barcode on a DVD, Blu-ray or 4K disc, or the "
		"movie's title (with its year, if you know it)",
		'attributes': _attrs(('title', 'Title', 'text'), ('year', 'Year', 'number'), ('format', 'Format', 'text'),
			('director', 'Director', 'text'), ('cast', 'Cast', 'text'), ('runtime', 'Runtime (min)', 'number'),
			('genre', 'Genre', 'text'), ('studio', 'Studio', 'text'), ('cover', 'Cover', 'image'),
			('imdb_id', 'IMDb ID', 'text'), ('imdb', 'IMDb page', 'text'))},
	'papers': {'name': 'Papers', 'code': 'DOI', 'hint': 'A DOI, such as 10.1000/xyz123, or its doi.org address',
		'attributes': _attrs(('title', 'Title', 'text'), ('authors', 'Authors', 'text'), ('journal', 'Journal', 'text'),
			('publisher', 'Publisher', 'text'), ('year', 'Year', 'number'))},
}


class LookupError_(Exception):
	"""A lookup that can't be answered: status is the HTTP status to give the app."""

	def __init__(self, status: int, message: str):
		super().__init__(message)
		self.status = status


def sources(config) -> list[dict]:
	"""Every source the apps can offer, with its attributes. Products only while a barcode catalog is on."""
	return [{'id': sid, **s} for sid, s in SOURCES.items() if sid != 'products' or catalogs.enabled(config)]


# ------------------------------------------------------------------ codes

def clean_isbn(code: str) -> str | None:
	"""The ISBN without spaces or hyphens, X upper case, if its check digit is right."""
	c = re.sub(r'[\s-]', '', code).upper()
	if re.fullmatch(r'[0-9]{9}[0-9X]', c):
		total = sum((10 - i) * (10 if ch == 'X' else int(ch)) for i, ch in enumerate(c))
		return c if total % 11 == 0 else None
	if re.fullmatch(r'97[89][0-9]{10}', c):
		total = sum(int(ch) * (1 if i % 2 == 0 else 3) for i, ch in enumerate(c))
		return c if total % 10 == 0 else None
	return None


def clean_vin(code: str) -> str | None:
	"""17 letters and digits, without I, O or Q. The check digit is only used in North America, so it isn't checked."""
	c = re.sub(r'[\s-]', '', code).upper()
	return c if re.fullmatch(r'[A-HJ-NPR-Z0-9]{17}', c) else None


def clean_doi(code: str) -> str | None:
	c = re.sub(r'^(https?://)?(dx\.)?doi\.org/|^doi:\s*', '', code.strip(), flags=re.I)
	return c if re.fullmatch(r'10\.[0-9]{4,9}/\S+', c) else None


def isbn13(isbn: str) -> str:
	"""A clean ISBN as ISBN-13, the barcode printed on the book."""
	if len(isbn) == 13:
		return isbn
	body = '978' + isbn[:9]
	check = (10 - sum(int(ch) * (1 if i % 2 == 0 else 3) for i, ch in enumerate(body)) % 10) % 10
	return body + str(check)


def clean_barcode(code: str) -> str | None:
	c = re.sub(r'[\s-]', '', code)
	return c if catalogs.valid_barcode(c) else None


def clean_movie(code: str) -> str | None:
	"""A disc's barcode, or else a typed title, its spaces tidied."""
	barcode = clean_barcode(code)
	if barcode:
		return barcode
	title = re.sub(r'\s+', ' ', code).strip()
	return title if 0 < len(title) <= 200 and re.search(r'\w', title) else None


CLEAN = {'books': clean_isbn, 'music': clean_barcode, 'vehicles': clean_vin, 'products': clean_barcode, 'papers': clean_doi,
	'movies': clean_movie}


# ------------------------------------------------------------------ sources

def _t(value) -> str:
	return str(value or '').strip()


def _year(value) -> str:
	m = re.search(r'\b(1[5-9][0-9]{2}|2[0-9]{3})\b', _t(value))
	return m.group(1) if m else ''


def _open_library(client: httpx.Client, isbn: str) -> dict | None:
	res = client.get('https://openlibrary.org/api/books', params={'bibkeys': f'ISBN:{isbn}', 'format': 'json', 'jscmd': 'data'})
	res.raise_for_status()
	book = res.json().get(f'ISBN:{isbn}')
	if not book or not _t(book.get('title')):
		return None
	cover = book.get('cover') or {}
	return {
		'title': _t(book.get('title')),
		'subtitle': _t(book.get('subtitle')),
		'authors': ', '.join(_t(a.get('name')) for a in book.get('authors') or [] if _t(a.get('name'))),
		'publisher': ', '.join(_t(p.get('name')) for p in book.get('publishers') or [] if _t(p.get('name'))),
		'year': _year(book.get('publish_date')),
		'pages': _t(book.get('number_of_pages')),
		'cover': _t(cover.get('large') or cover.get('medium')) or _work_cover(client, _t(book.get('key'))),
	}


def _work_cover(client: httpx.Client, edition_key: str) -> str:
	"""An edition without a cover of its own often has one on its work, the record its editions share.
	'' when it hasn't, or Open Library doesn't answer: the book is still found."""
	if not re.fullmatch(r'/books/OL[0-9]+M', edition_key):
		return ''
	try:
		edition = client.get(f'https://openlibrary.org{edition_key}.json')
		edition.raise_for_status()
		work = next((_t(w.get('key')) for w in edition.json().get('works') or [] if isinstance(w, dict)), '')
		if not re.fullmatch(r'/works/OL[0-9]+W', work):
			return ''
		res = client.get(f'https://openlibrary.org{work}.json')
		res.raise_for_status()
		covers = [c for c in res.json().get('covers') or [] if isinstance(c, int) and c > 0]
	except (httpx.HTTPError, ValueError, AttributeError):
		return ''
	return f'https://covers.openlibrary.org/b/id/{covers[0]}-L.jpg' if covers else ''


def _google_books(client: httpx.Client, isbn: str) -> dict | None:
	res = client.get('https://www.googleapis.com/books/v1/volumes', params={'q': f'isbn:{isbn}'})
	res.raise_for_status()
	items = res.json().get('items') or []
	info = (items[0] if items else {}).get('volumeInfo') or {}
	if not _t(info.get('title')):
		return None
	images = info.get('imageLinks') or {}
	cover = _t(images.get('thumbnail') or images.get('smallThumbnail'))
	return {
		'title': _t(info.get('title')),
		'subtitle': _t(info.get('subtitle')),
		'authors': ', '.join(_t(a) for a in info.get('authors') or [] if _t(a)),
		'publisher': _t(info.get('publisher')),
		'year': _year(info.get('publishedDate')),
		'pages': _t(info.get('pageCount')),
		'cover': re.sub(r'^http://', 'https://', cover),
	}


def _musicbrainz(client: httpx.Client, code: str) -> dict | None:
	res = client.get('https://musicbrainz.org/ws/2/release/', params={'query': f'barcode:{code}', 'fmt': 'json', 'limit': 1})
	res.raise_for_status()
	releases = res.json().get('releases') or []
	r = releases[0] if releases else None
	if not r or not _t(r.get('title')):
		return None
	artist = ''.join(_t(c.get('name')) + (c.get('joinphrase') or '') for c in r.get('artist-credit') or []).strip()
	labels = [_t((li.get('label') or {}).get('name')) for li in r.get('label-info') or []]
	formats = [_t(m.get('format')) for m in r.get('media') or []]
	cover = ''
	if r.get('id'):
		# The Cover Art Archive has covers for many releases, not all: ask before giving its address
		url = f"https://coverartarchive.org/release/{r['id']}/front-500"
		try:
			if client.head(url, follow_redirects=True).status_code == 200:
				cover = url
		except httpx.HTTPError:
			pass
	return {
		'title': _t(r.get('title')),
		'artist': artist,
		'year': _year(r.get('date')),
		'label': next((l for l in labels if l), ''),
		'format': ', '.join(dict.fromkeys(f for f in formats if f)),
		'cover': cover,
	}


def _vpic(client: httpx.Client, vin: str) -> dict | None:
	res = client.get(f'https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{vin}', params={'format': 'json'})
	res.raise_for_status()
	results = res.json().get('Results') or []
	v = results[0] if results else {}
	if not _t(v.get('Make')):
		return None
	return {
		'make': _t(v.get('Make')).title(),
		'model': _t(v.get('Model')),
		'year': _t(v.get('ModelYear')),
		'trim': _t(v.get('Trim')),
		'body': _t(v.get('BodyClass')),
	}


def _crossref(client: httpx.Client, doi: str) -> dict | None:
	res = client.get(f'https://api.crossref.org/works/{doi}')
	if res.status_code == 404:
		return None
	res.raise_for_status()
	m = res.json().get('message') or {}
	title = _t((m.get('title') or [''])[0])
	if not title:
		return None
	authors = [' '.join(x for x in (_t(a.get('given')), _t(a.get('family'))) if x) or _t(a.get('name'))
		for a in m.get('author') or []]
	parts = ((m.get('issued') or {}).get('date-parts') or [[None]])[0]
	return {
		'title': title,
		'authors': ', '.join(a for a in authors if a),
		'journal': _t((m.get('container-title') or [''])[0]),
		'publisher': _t(m.get('publisher')),
		'year': _t(parts[0] if parts else ''),
	}


def _book_catalogs(client: httpx.Client, isbn: str, config) -> dict | None:
	"""A book's barcode is its ISBN-13, and shops list books in the barcode catalogs: UPCitemdb has covers that
	Open Library and Google Books lack. Asked last, for what they left empty, and only while a catalog is on."""
	on = [p['id'] for p in catalogs.providers(config) if p['on']]
	if not on:
		return None
	hit, unreachable = catalogs.lookup(isbn13(isbn), client, on, config.off_user_agent)
	if unreachable:
		raise httpx.ConnectError('no catalog answered')
	if not hit:
		return None
	return {'title': hit['name'], 'cover': hit['image_url'], '_found_in': catalogs.PROVIDERS.get(hit['source'], hit['source'])}


def _products(client: httpx.Client, code: str, config) -> dict | None:
	on = [p['id'] for p in catalogs.providers(config) if p['on']]
	hit, unreachable = catalogs.lookup(code, client, on, config.off_user_agent)
	if unreachable:
		raise httpx.ConnectError('no catalog answered')
	if not hit:
		return None
	return {'name': hit['name'], 'brand': hit['brand'], 'category': hit['categories'], 'picture': hit['image_url'],
		'_found_in': catalogs.PROVIDERS.get(hit['source'], hit['source'])}


# ------------------------------------------------------------------ movies

# A disc's format, from its catalog title: the first that matches, so a 4K disc sold with a Blu-ray is 4K
FORMATS = [
	('4K Ultra HD', r'4k|ultra\s*hd|\buhd\b'),
	('Blu-ray 3D', r'blu-?\s*ray\s*3d|3d\s*blu-?\s*ray'),
	('HD DVD', r'\bhd\s*-?dvd\b'),
	('Blu-ray', r'blu-?\s*ray|\bbd\b'),
	('DVD', r'\bdvd\b'),
]
# Words a shop adds to a film's title: its edition, format and extras
EDITION_WORDS = re.compile(r'''(?ix)\b(
	(?:\d+(?:st|nd|rd|th)\s+)?anniversary(?:\s+edition)?
	| (?:special|collector'?s|limited|deluxe|ultimate|definitive|remastered|restored|criterion|steelbook|theatrical|extended|unrated)
		(?:\s+(?:edition|cut|version|collection))?
	| director'?s\s+cut | widescreen | full\s*screen | (?:with\s+|includes\s+|\+\s*)?digital\s+(?:copy|hd|code)
	| ultraviolet | (?:\d|two|three|four)[-\s]?disc(?:s)?(?:\s+set)? | 4k\s+ultra\s+hd | ultra\s*hd | uhd | 4k
	| blu-?\s*ray(?:\s*3d)? | hd\s*-?dvd | dvd | \bbd\b
	)\b''')
TMDB_API = 'https://api.themoviedb.org/3'
TMDB_IMAGES = 'https://image.tmdb.org/t/p/w500'
# TMDB's terms: its logo (an approved one, less prominent than Basil's) and this notice, where its data is used
TMDB_ATTRIBUTION = {
	'name': 'TMDB',
	'notice': 'This product uses the TMDB API but is not endorsed or certified by TMDB.',
	'logo': 'https://www.themoviedb.org/assets/v4/logos/v2/blue_short-8e7b30f73a4020692ccca9c88bafe5dcb6f8a62a4c6bc55cd9ba82bb2cd95f6c.svg',
	'url': 'https://www.themoviedb.org',
}
WIKIDATA_API = 'https://www.wikidata.org/w/api.php'
# Wikidata items that are films (P31): film, feature, animated, animated feature, short, TV, silent, 3D, documentary
FILM_CLASSES = {'Q11424', 'Q24869', 'Q202866', 'Q17517379', 'Q24862', 'Q506240', 'Q226730', 'Q229390', 'Q93204'}
CAST = 5


def valid_tmdb_key(key: str) -> bool:
	"""A v3 API key (32 hexadecimal characters) or a v4 read access token (a JWT)."""
	return bool(re.fullmatch(r'[0-9a-f]{32}', key) or re.fullmatch(r'eyJ[\w-]+\.[\w-]+\.[\w-]+', key))


def clean_movie_title(raw: str) -> tuple[str, str, str]:
	"""(title, format, year) from a shop's title: "The Matrix [10th Anniversary] [Blu-ray] [1999]" is
	("The Matrix", "Blu-ray", "1999"). Only a year in brackets counts, as films like 1917 have one in their name."""
	raw = _t(raw)
	fmt = next((name for name, pattern in FORMATS if re.search(pattern, raw, re.I)), '')
	brackets = re.findall(r'[\[(]([^\])]*)[\])]', raw)
	year = next((m.group(1) for b in brackets for m in [re.fullmatch(r'\s*(1[89][0-9]{2}|2[0-9]{3})\s*', b)] if m), '')
	title = re.sub(r'[\[({][^\])}]*[\])}]', ' ', raw)
	title = EDITION_WORDS.sub(' ', title)
	# What the words left: "The Matrix - " or "Alien / +"
	title = re.sub(r'\s+', ' ', title)
	title = re.sub(r'(\s*[-–—:/+,&|]\s*)+$', '', title).strip()
	title = re.sub(r'^(\s*[-–—:/+,&|]\s*)+', '', title).strip()
	return title, fmt, year


def _year_fits(found: str, wanted: str, slack: int) -> bool:
	return not wanted or (found.isdigit() and abs(int(found) - int(wanted)) <= slack)


def _best(candidates: list[dict], title: str, year: str) -> dict | None:
	"""The candidate to take: the year must match when there is one (a year off is allowed, as a film opens
	in different years in different countries), the same title first, and otherwise the database's order."""
	same = lambda c: norm_title(c['title']) == norm_title(title)
	for slack in (0, 1):
		fits = [c for c in candidates if _year_fits(c['year'], year, slack)]
		if fits:
			return next((c for c in fits if same(c)), fits[0])
	return None


def norm_title(value: str) -> str:
	return re.sub(r'[^0-9a-z]', '', _t(value).lower())


def _tmdb_get(client: httpx.Client, key: str, path: str, params: dict) -> dict:
	# A v4 read access token goes in a header, a v3 key as a parameter
	if key.startswith('eyJ'):
		res = client.get(TMDB_API + path, params=params, headers={'Authorization': f'Bearer {key}'})
	else:
		res = client.get(TMDB_API + path, params={**params, 'api_key': key})
	res.raise_for_status()
	return res.json()


def _tmdb(client: httpx.Client, key: str, title: str, year: str) -> dict | None:
	found = _tmdb_get(client, key, '/search/movie', {'query': title, 'include_adult': 'false', 'language': 'en-US'})
	candidates = [{'id': r.get('id'), 'title': _t(r.get('title')), 'year': _year(r.get('release_date'))}
		for r in found.get('results') or [] if isinstance(r, dict) and r.get('id')]
	pick = _best(candidates, title, year)
	if not pick:
		return None
	m = _tmdb_get(client, key, f"/movie/{int(pick['id'])}", {'append_to_response': 'credits', 'language': 'en-US'})
	credits = m.get('credits') or {}
	cast = sorted((c for c in credits.get('cast') or [] if _t(c.get('name'))), key=lambda c: c.get('order', 999))
	imdb = _t(m.get('imdb_id'))
	return {
		'title': _t(m.get('title')) or pick['title'],
		'year': _year(m.get('release_date')) or pick['year'],
		'director': ', '.join(dict.fromkeys(_t(c.get('name')) for c in credits.get('crew') or [] if c.get('job') == 'Director' and _t(c.get('name')))),
		'cast': ', '.join(_t(c.get('name')) for c in cast[:CAST]),
		'runtime': _t(m.get('runtime')) if m.get('runtime') else '',
		'genre': ', '.join(_t(g.get('name')) for g in (m.get('genres') or [])[:3] if _t(g.get('name'))),
		'studio': next((_t(c.get('name')) for c in m.get('production_companies') or [] if _t(c.get('name'))), ''),
		'cover': TMDB_IMAGES + m['poster_path'] if _t(m.get('poster_path')).startswith('/') else '',
		'imdb_id': imdb if re.fullmatch(r'tt[0-9]+', imdb) else '',
	}


def _claims(entity: dict, prop: str) -> list:
	"""The values of an item's statements about prop, in Wikidata's order."""
	out = []
	for c in (entity.get('claims') or {}).get(prop) or []:
		value = ((c.get('mainsnak') or {}).get('datavalue') or {}).get('value')
		if value is not None and c.get('rank') != 'deprecated':
			out.append(value)
	return out


def _ids(entity: dict, prop: str) -> list[str]:
	return [v['id'] for v in _claims(entity, prop) if isinstance(v, dict) and _t(v.get('id')).startswith('Q')]


def _wikidata(client: httpx.Client, title: str, year: str) -> dict | None:
	res = client.get(WIKIDATA_API, params={'action': 'wbsearchentities', 'search': title, 'language': 'en', 'uselang': 'en',
		'type': 'item', 'limit': 10, 'format': 'json'})
	res.raise_for_status()
	hits = [h for h in res.json().get('search') or [] if isinstance(h, dict) and _t(h.get('id')).startswith('Q')]
	if not hits:
		return None
	res = client.get(WIKIDATA_API, params={'action': 'wbgetentities', 'ids': '|'.join(h['id'] for h in hits),
		'props': 'claims|labels', 'languages': 'en', 'format': 'json'})
	res.raise_for_status()
	entities = res.json().get('entities') or {}
	described = {h['id']: _t(h.get('description')).lower() for h in hits}
	candidates = []
	for h in hits:
		e = entities.get(h['id']) or {}
		# Films only: not the novel, the franchise or the soundtrack
		if not (FILM_CLASSES & set(_ids(e, 'P31')) or re.search(r'\bfilm\b', described[h['id']])):
			continue
		dates = [_year(v.get('time')) for v in _claims(e, 'P577') if isinstance(v, dict)]
		label = _t(((e.get('labels') or {}).get('en') or {}).get('value')) or _t(h.get('label'))
		candidates.append({'id': h['id'], 'title': label, 'year': min((d for d in dates if d), default=''), 'entity': e})
	pick = _best(candidates, title, year)
	if not pick:
		return None
	e = pick['entity']
	directors, cast, genres, studios = _ids(e, 'P57'), _ids(e, 'P161')[:CAST], _ids(e, 'P136')[:3], _ids(e, 'P272')[:1]
	names = {}
	wanted = list(dict.fromkeys(directors + cast + genres + studios))
	if wanted:
		try:
			res = client.get(WIKIDATA_API, params={'action': 'wbgetentities', 'ids': '|'.join(wanted[:50]), 'props': 'labels',
				'languages': 'en', 'format': 'json'})
			res.raise_for_status()
			names = {q: _t(((v.get('labels') or {}).get('en') or {}).get('value')) for q, v in (res.json().get('entities') or {}).items()}
		except (httpx.HTTPError, ValueError, AttributeError):
			pass  # the film is still found, without its people
	label = lambda qs: ', '.join(n for n in (names.get(q, '') for q in qs) if n)
	runtime = ''
	for v in _claims(e, 'P2047'):
		if isinstance(v, dict):
			try:
				amount = float(str(v.get('amount', '')).lstrip('+'))
			except ValueError:
				continue
			unit = _t(v.get('unit')).rsplit('/', 1)[-1]
			minutes = amount * 60 if unit == 'Q25235' else amount / 60 if unit == 'Q11574' else amount
			runtime = str(round(minutes))
			break
	imdb = next((v for v in _claims(e, 'P345') if isinstance(v, str) and re.fullmatch(r'tt[0-9]+', v)), '')
	return {'title': pick['title'], 'year': pick['year'], 'director': label(directors), 'cast': label(cast),
		'runtime': runtime, 'genre': label(genres), 'studio': label(studios), 'imdb_id': imdb}


def _movies(client: httpx.Client, code: str, config) -> dict | None:
	"""A disc's barcode: the catalogs name the product, whose title is cleaned up and looked up in TMDB (with
	the admin's key) or Wikidata. A typed title skips the catalogs."""
	base, found_in = {}, []
	if catalogs.valid_barcode(code):
		on = [p['id'] for p in catalogs.providers(config) if p['on']]
		if not on:
			raise LookupError_(400, "This server has no barcode catalog turned on to name the disc: type the movie's "
				'title instead, or an admin can turn one on under Product lookup.')
		hit, unreachable = catalogs.lookup(code, client, on)
		if unreachable:
			raise httpx.ConnectError('no catalog answered')
		if not hit:
			return None
		title, fmt, year = clean_movie_title(hit['name'])
		base = {'title': title or hit['name'], 'format': fmt, 'year': year, 'studio': hit['brand'], 'cover': hit['image_url']}
		found_in.append(catalogs.PROVIDERS.get(hit['source'], hit['source']))
	else:
		title, fmt, year = clean_movie_title(code)
		base = {'title': title or code, 'format': fmt, 'year': year}
	film, attribution, failed = None, None, []
	key = config.tmdb_api_key
	databases = ([('TMDB', lambda: _tmdb(client, key, base['title'], base['year']))] if key else []) + [
		('Wikidata', lambda: _wikidata(client, base['title'], base['year']))]
	for name, ask in databases:
		try:
			film = ask()
		except (httpx.HTTPError, ValueError, AttributeError, TypeError, KeyError):
			failed.append(name)
			continue
		if film:
			found_in.append(name)
			attribution = TMDB_ATTRIBUTION if name == 'TMDB' else None
			break
	if not film:
		if not found_in:
			# A typed title no movie database knows, or none could be asked
			if len(failed) == len(databases):
				raise httpx.ConnectError('no movie database answered')
			return None
		film = {}
	# The movie database's facts, over what the shop's title gave; the disc's own format, studio and photo stay
	values = {**base, **{k: v for k, v in film.items() if v}}
	values['studio'] = base.get('studio') or film.get('studio', '')
	values['cover'] = film.get('cover') or base.get('cover', '')
	values['format'] = base['format']
	if values.get('imdb_id'):
		values['imdb'] = f"https://www.imdb.com/title/{values['imdb_id']}/"
	return {**values, '_found_in': ' and '.join(found_in), '_attribution': attribution}


# source -> [(database name, ask)], tried in order
def _chain(source: str, config):
	return {
		'books': [('Open Library', _open_library), ('Google Books', _google_books),
			('the barcode catalogs', lambda client, code: _book_catalogs(client, code, config))],
		'music': [('MusicBrainz', _musicbrainz)],
		'vehicles': [('NHTSA vPIC', _vpic)],
		'papers': [('Crossref', _crossref)],
		'products': [('the barcode catalogs', lambda client, code: _products(client, code, config))],
		'movies': [('the barcode catalogs or the movie databases', lambda client, code: _movies(client, code, config))],
	}[source]


def lookup(source: str, code: str, config, client: httpx.Client | None = None) -> dict:
	"""{"source", "code", "found_in", "values": {attribute id: text}}, every attribute present ('' if unknown),
	and "attribution" when the answer uses a database whose terms ask for one (TMDB).
	Raises LookupError_ for an unknown source (404), a code that isn't one (400), nothing found (404) or no
	database reachable (502)."""
	if source not in SOURCES or (source == 'products' and not catalogs.enabled(config)):
		raise LookupError_(404, f'There is no lookup called {source}.')
	spec = SOURCES[source]
	clean = CLEAN[source](code or '')
	if not clean:
		raise LookupError_(400, f"{code.strip()} isn't a valid {spec['code']}.")
	own = client is None
	client = client or httpx.Client(timeout=TIMEOUT, headers={'User-Agent': catalogs.USER_AGENT}, follow_redirects=True)
	chain = _chain(source, config)
	failed = []
	found_in = None
	attribution = None
	values = {}
	try:
		for name, ask in chain:
			try:
				hit = ask(client, clean)
			except (httpx.HTTPError, ValueError):
				failed.append(name)
				continue
			if not hit:
				continue
			their_name = hit.pop('_found_in', name)
			credit = hit.pop('_attribution', None)
			if found_in is None:
				attribution = credit
				# The first database that knows it answers; the rest only fill what it left empty
				found_in = their_name
				values = {a['id']: _t(hit.get(a['id'])) for a in spec['attributes']}
			else:
				values.update({k: _t(hit.get(k)) for k, v in values.items() if not v and _t(hit.get(k))})
			# Later databases are asked only for a missing picture: other fields can rightly be empty (most books
			# have no subtitle), and a catalog like UPCitemdb allows few lookups a day
			if all(values[a['id']] for a in spec['attributes'] if a['type'] == 'image'):
				break
	finally:
		if own:
			client.close()
	if found_in is not None:
		out = {'source': source, 'code': clean, 'found_in': found_in, 'values': values}
		if attribution:
			out['attribution'] = attribution
		return out
	if len(failed) == len(chain):
		raise LookupError_(502, "The server couldn't reach " + ' or '.join(failed) + '.')
	raise LookupError_(404, f"No match for {spec['code']} {clean}.")


# ------------------------------------------------------------------ a field's setting

def clean_setting(value) -> str | None:
	"""userfields.lookup as saved: None, or JSON {"source", "fill": {attribute id: field name}}. Accepts the
	object or its JSON text; anything else is an error."""
	if value is None or value == '':
		return None
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			raise GrocyError('lookup must be {"source": ..., "fill": {...}} or null')
	if not isinstance(value, dict) or value.get('source') not in SOURCES:
		raise GrocyError('lookup needs a source: ' + ', '.join(SOURCES))
	fill = value.get('fill') or {}
	ids = {a['id'] for a in SOURCES[value['source']]['attributes']}
	if not isinstance(fill, dict) or any(k not in ids or not isinstance(v, str) for k, v in fill.items()):
		raise GrocyError(f"lookup.fill maps {value['source']}'s attributes ({', '.join(sorted(ids))}) to field names")
	fill = {k: v.strip() for k, v in fill.items() if v.strip()}
	return json.dumps({'source': value['source'], 'fill': fill}, separators=(',', ':'))
