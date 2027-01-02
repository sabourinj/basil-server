"""Looking up a code typed or scanned into a custom field in a public database, to fill the entity's other
fields (userfields.lookup, migration 9012). Every source is free and needs no account:

	books     ISBN-10 or ISBN-13   Open Library, then Google Books; a cover from the book's other editions on
	                               Open Library, or else the barcode catalogs, when its own has none
	music     CD or vinyl barcode  MusicBrainz, with the cover from the Cover Art Archive
	vehicles  VIN                  NHTSA's vPIC (vehicles sold in North America decode best)
	products  UPC or EAN           the server's barcode catalogs, in the admin's order (services/catalogs.py)
	papers    DOI                  Crossref

A source's first database that knows the code answers; what it leaves empty (a book with no cover) is filled
from the next ones, which are asked only while a picture is missing.

Each source answers with the same attribute ids every time, listed in SOURCES; an "image" attribute is a
picture's address, for a picture or file field. A field's lookup setting maps attribute ids to the names of
the entity's fields: {"source": "books", "fill": {"title": "title", "authors": "author"}}.

Only the code is sent to the database.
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


CLEAN = {'books': clean_isbn, 'music': clean_barcode, 'vehicles': clean_vin, 'products': clean_barcode, 'papers': clean_doi}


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


# source -> [(database name, ask)], tried in order
def _chain(source: str, config):
	return {
		'books': [('Open Library', _open_library), ('Google Books', _google_books),
			('the barcode catalogs', lambda client, code: _book_catalogs(client, code, config))],
		'music': [('MusicBrainz', _musicbrainz)],
		'vehicles': [('NHTSA vPIC', _vpic)],
		'papers': [('Crossref', _crossref)],
		'products': [('the barcode catalogs', lambda client, code: _products(client, code, config))],
	}[source]


def lookup(source: str, code: str, config, client: httpx.Client | None = None) -> dict:
	"""{"source", "code", "found_in", "values": {attribute id: text}}, every attribute present ('' if unknown).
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
			if found_in is None:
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
		return {'source': source, 'code': clean, 'found_in': found_in, 'values': values}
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
