"""Sharing products with Open Food Facts from Activity review (sabourinj/Basil#31; migration 9044).

Someone who looks products over (admins, Manage on stock) can send OFF what a package says: its name, brand
and quantity as printed, a front photo taken now (required) and, if they like, photos of the ingredients and
the nutrition table. Nothing goes without a person: the server sends only what a client posts, with the
person's word that they took the photos and read the details off the package, as OFF's terms ask.

It upserts: a barcode OFF doesn't know becomes a new product there, and a product OFF knows gets the fields
and photos it lacks. A field or photo OFF already has is never sent, so nothing of OFF's is overwritten.

Each try is a basil_off_contributions row (what was sent, when, by whom, how it went). A send is refused only
when an earlier row already sent every field and photo in it to the same server; after a partial or failed
one, a retry sends what's missing. "Not this one" records a decline, and the product stops being offered.

One OFF account per server, made by the admin on OFF and entered on the admin page (Config.off_account). Its
password never leaves the server: it isn't returned, logged or stored in a row. Each edit carries
app_name=Basil, app_version and app_uuid, a salted hash of the Basil user id (the salt is random, kept per
server), so OFF's moderators can tell people apart without learning who they are.

OFF's API v2 (https://openfoodfacts.github.io/openfoodfacts-server/api/): reads from /api/v2/product, writes
to /cgi/product_jqm2.pl and photos to /cgi/product_image_upload.pl, with the account's user_id and password on
each POST rather than a session (sessions are tied to one IP address, and a household sends rarely). The admin
can switch to OFF's staging server, world.openfoodfacts.net, which sits behind HTTP basic auth off/off.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import re
import secrets

import httpx

from ..config import VERSION
from ..errors import GrocyError
from . import catalogs, variable_measure

PRODUCTION = 'world.openfoodfacts.org'
STAGING = 'world.openfoodfacts.net'
STAGING_AUTH = ('off', 'off')  # OFF publishes it: the staging server is closed to robots, not to people
TIMEOUT = 30

# What Basil may send, all read off the package by the person sending it
FIELDS = ('product_name', 'brands', 'quantity')
IMAGES = ('front', 'ingredients', 'nutrition')
MAX_FIELD = 200
MAX_PHOTO_BYTES = 6 * 1024 * 1024  # three of them, base64-encoded, fit the 20 MB a request may be
MIN_PHOTO = (640, 160)  # OFF refuses anything smaller
MAX_BARCODES = 5  # OFF allows 15 reads a minute; a product rarely has more than one or two
READ_FIELDS = 'code,product_name,brands,quantity,lang,image_front_url,image_ingredients_url,image_nutrition_url'
COMMENT = 'Added with Basil'


class OffError(Exception):
	"""OFF couldn't be reached, or refused: the message is safe to show (it never holds the password)."""


def configured(config) -> bool:
	return config.off_account is not None


def server(config) -> str:
	return STAGING if config.off_staging else PRODUCTION


def _app_uuid(config, user_id: int | None) -> str:
	"""A stable id for a Basil user that OFF can't tie back to them: sha256 of a random per-server salt and the id."""
	salt = config.server_settings().get('off_uuid_salt')
	if not salt:
		salt = secrets.token_hex(16)
		config.save_server_settings({'off_uuid_salt': salt})
	return hashlib.sha256(f'{salt}:{user_id}'.encode()).hexdigest()[:32]


def _text(value) -> str:
	return str(value or '').strip()


# ------------------------------------------------------------------ talking to OFF

class Client:
	"""OFF's v2 API, behind one small interface so it can move to v3 once v3's writes settle."""

	def __init__(self, config, http: httpx.Client | None = None):
		self.config = config
		self.host = server(config)
		self.http = http
		self.headers = {'User-Agent': config.off_user_agent}
		self.auth = STAGING_AUTH if self.host == STAGING else None

	def _request(self, method: str, path: str, **kw) -> httpx.Response:
		own = self.http is None
		http = self.http or httpx.Client(timeout=TIMEOUT, follow_redirects=True)
		try:
			return http.request(method, f'https://{self.host}{path}', headers=self.headers, auth=self.auth, **kw)
		except httpx.HTTPError as ex:
			# The exception's text can hold the URL, never the password (that goes in the body)
			raise OffError(f"Couldn't reach Open Food Facts ({type(ex).__name__})") from None
		finally:
			if own:
				http.close()

	def _account(self, user_id: int | None) -> dict:
		account = self.config.off_account
		if account is None:
			raise OffError('No Open Food Facts account is set up on this server')
		return {'user_id': account[0], 'password': account[1], 'app_name': 'Basil', 'app_version': VERSION,
			'app_uuid': _app_uuid(self.config, user_id)}

	def product(self, code: str) -> dict | None:
		"""What OFF has for a barcode: {"fields": {...}, "images": {"front": bool, ...}}, or None if it doesn't
		know it."""
		res = self._request('GET', f'/api/v2/product/{code}.json', params={'fields': READ_FIELDS})
		if res.status_code == 404:
			return None
		if res.status_code >= 400:
			raise OffError(f'Open Food Facts answered {res.status_code}')
		try:
			data = res.json()
		except ValueError:
			raise OffError("Open Food Facts' answer wasn't JSON") from None
		if data.get('status') != 1:
			return None
		p = data.get('product') or {}
		return {
			'fields': {f: _text(p.get(f)) or None for f in FIELDS},
			'images': {i: bool(_text(p.get(f'image_{i}_url'))) for i in IMAGES},
		}

	def sign_in(self) -> bool:
		"""Whether OFF takes the account's user id and password (/cgi/auth.pl: 200 if so, 403 if not)."""
		data = self._account(None)
		res = self._request('POST', '/cgi/auth.pl', data={'user_id': data['user_id'], 'password': data['password'], 'body': '1'})
		if res.status_code in (401, 403):
			return False
		if res.status_code >= 400:
			raise OffError(f'Open Food Facts answered {res.status_code}')
		return True

	def write(self, code: str, fields: dict, user_id: int | None) -> None:
		"""Adds the product, or the fields, through /cgi/product_jqm2.pl."""
		res = self._request('POST', '/cgi/product_jqm2.pl', data={
			'code': code, **self._account(user_id), 'comment': COMMENT, **fields})
		body = self._json(res)
		if res.status_code >= 400 or body.get('status') not in (1, '1'):
			raise OffError('Open Food Facts refused the product: ' + (_text(body.get('status_verbose')) or f'answer {res.status_code}'))

	def upload(self, code: str, field: str, photo: bytes, mime: str, user_id: int | None) -> dict:
		"""Uploads one photo through /cgi/product_image_upload.pl -> {"imgid": ...}."""
		ext = mime.split('/')[-1]
		res = self._request('POST', '/cgi/product_image_upload.pl',
			data={'code': code, 'imagefield': field, **self._account(user_id), 'comment': COMMENT},
			files={f'imgupload_{field}': (f'{code}_{field}.{ext}', photo, mime)})
		body = self._json(res)
		if res.status_code >= 400 or _text(body.get('status')) not in ('status ok', '1', 'ok'):
			reason = _text(body.get('error') or body.get('status_verbose') or body.get('status')) or f'answer {res.status_code}'
			raise OffError(f'Open Food Facts refused the {field} photo: {reason}')
		image = body.get('image') or {}
		return {'imgid': image.get('imgid')}

	@staticmethod
	def _json(res: httpx.Response) -> dict:
		try:
			data = res.json()
		except ValueError:
			return {}
		return data if isinstance(data, dict) else {}


# ------------------------------------------------------------------ what's recorded

def _row(db, r: dict, names: dict) -> dict:
	return {
		'id': r['id'], 'barcode': r['barcode'], 'status': r['status'],
		'fields': json.loads(r['fields']) if r['fields'] else {},
		'images': sorted(json.loads(r['images'])) if r['images'] else [],
		'server': r['server'], 'error': r['error'], 'created': r['created'],
		'created_by': r['created_by'], 'created_by_name': names.get(r['created_by']) if r['created_by'] else None,
	}


def _names(db) -> dict:
	rows = db.query("SELECT id, TRIM(COALESCE(NULLIF(TRIM(COALESCE(first_name, '') || ' ' || COALESCE(last_name, '')), ''), username)) AS name FROM users")
	return {r['id']: r['name'] for r in rows}


def contributions(db, barcode: str, host: str) -> list[dict]:
	rows = db.query('SELECT * FROM basil_off_contributions WHERE barcode = ? AND server = ? ORDER BY id DESC', [barcode, host])
	names = _names(db) if rows else {}
	return [_row(db, r, names) for r in rows]


def already_sent(db, barcode: str, host: str) -> tuple[dict, set]:
	"""({field: value}, {photo}) that earlier contributions got to OFF on this server."""
	fields, images = {}, set()
	for r in db.query("SELECT fields, images, status FROM basil_off_contributions WHERE barcode = ? AND server = ? "
			"AND status IN ('sent', 'partial') ORDER BY id", [barcode, host]):
		fields.update(json.loads(r['fields']) if r['fields'] else {})
		images.update(json.loads(r['images']) if r['images'] else {})
	return fields, images


def record(db, product_id, barcode: str, status: str, host: str, user_id, fields=None, images=None, error=None) -> int:
	return db.insert('basil_off_contributions', {
		'product_id': product_id, 'barcode': barcode, 'status': status, 'server': host, 'created_by': user_id,
		'fields': json.dumps(fields) if fields is not None else None,
		'images': json.dumps(images) if images is not None else None,
		'error': error,
	})


# ------------------------------------------------------------------ the preview

def barcodes(db, product_id: int) -> list[str]:
	"""A product's barcodes OFF could know: EAN/UPC-like, not a store's own label."""
	rows = db.query('SELECT barcode FROM product_barcodes WHERE product_id = ? ORDER BY id', [product_id])
	out = []
	for r in rows:
		code = _text(r['barcode'])
		if catalogs.valid_barcode(code) and not variable_measure.is_store_label(code) and code not in out:
			out.append(code)
	return out[:MAX_BARCODES]


def prefill(product: dict) -> dict:
	"""Basil's values to start the dialog from, each to be checked against the package. Quantity is left for the
	person: the "Package: 500 g" in a description came from a catalog, which OFF's terms rule out."""
	return {'product_name': _text(product.get('name')) or None, 'brands': _text(product.get('brand')) or None, 'quantity': None}


def missing(off: dict | None) -> tuple[list[str], list[str]]:
	"""(fields, photos) OFF lacks: every one, for a barcode it doesn't know."""
	if off is None:
		return list(FIELDS), list(IMAGES)
	return [f for f in FIELDS if not off['fields'].get(f)], [i for i in IMAGES if not off['images'].get(i)]


def preview(db, config, product: dict, client: Client) -> dict:
	host = client.host
	start = prefill(product)
	out = []
	for code in barcodes(db, product['id']):
		entry = {'barcode': code, 'reachable': True, 'known': None, 'off': None, 'missing_fields': [],
			'missing_images': [], 'would_fill': {}}
		try:
			off = client.product(code)
		except OffError as ex:
			entry.update({'reachable': False, 'error': str(ex)})
			off = False
		if off is not False:
			fields, images = missing(off)
			sent_fields, sent_images = already_sent(db, code, host)
			entry.update({
				'known': off is not None,
				'off': off,
				'missing_fields': fields,
				'missing_images': images,
				# What Basil's own values would fill, before the person checks them against the package
				'would_fill': {f: start[f] for f in fields if start.get(f) and sent_fields.get(f) != start[f]},
			})
		history = contributions(db, code, host)
		entry['contributions'] = history
		entry['declined'] = any(c['status'] == 'declined' for c in history)
		# Offered while OFF lacks something and nobody chose "Not this one"
		entry['offer'] = bool(entry['reachable'] and not entry['declined'] and (entry['missing_fields'] or entry['missing_images']))
		out.append(entry)
	return {
		'product_id': product['id'], 'name': product.get('name'), 'server': host,
		'prefill': start, 'barcodes': out, 'offer': any(b['offer'] for b in out),
	}


# ------------------------------------------------------------------ sending

DATA_URL = re.compile(r'^data:(image/[a-z0-9.+-]+);base64,', re.I)


def clean_photo(value, name: str) -> tuple[bytes, str]:
	"""(bytes, mime) for a photo sent as base64 or a data: URL, checked to be a JPEG, PNG or WebP of at least
	640x160 pixels."""
	if not isinstance(value, str) or not value.strip():
		raise GrocyError(f'The {name} photo must be an image, as base64')
	raw = DATA_URL.sub('', value.strip(), count=1)
	if len(raw) > MAX_PHOTO_BYTES * 4 // 3 + 4:
		raise GrocyError(f'The {name} photo is too big: at most {MAX_PHOTO_BYTES // (1024 * 1024)} MB')
	try:
		data = base64.b64decode(raw, validate=True)
	except (binascii.Error, ValueError):
		raise GrocyError(f'The {name} photo must be an image, as base64') from None
	from PIL import Image, UnidentifiedImageError
	try:
		with Image.open(io.BytesIO(data)) as img:
			kind, size = (img.format or '').upper(), img.size
	except (UnidentifiedImageError, OSError):
		raise GrocyError(f"The {name} photo isn't a picture Basil can read") from None
	mime = {'JPEG': 'image/jpeg', 'PNG': 'image/png', 'WEBP': 'image/webp'}.get(kind)
	if not mime:
		raise GrocyError(f'The {name} photo must be a JPEG, PNG or WebP')
	if max(size) < MIN_PHOTO[0] or min(size) < MIN_PHOTO[1]:
		raise GrocyError(f'The {name} photo is too small for Open Food Facts: at least {MIN_PHOTO[0]}x{MIN_PHOTO[1]} pixels')
	return data, mime


def clean_send(body: dict, db, product_id: int) -> dict:
	"""The request, checked: {"barcode", "fields": {...}, "photos": {field: (bytes, mime)}}."""
	if body.get('confirmed') is not True:
		raise GrocyError('Confirm that you took these photos and read these details off the package ("confirmed": true)')
	code = _text(body.get('barcode'))
	if code not in barcodes(db, product_id):
		raise GrocyError(f"{code or 'That'} isn't one of this product's barcodes that Open Food Facts could know")
	fields = {}
	for f in FIELDS:
		value = body.get(f)
		if value is None:
			continue
		if not isinstance(value, str) or len(value.strip()) > MAX_FIELD:
			raise GrocyError(f'{f} must be text of at most {MAX_FIELD} characters')
		if value.strip():
			fields[f] = ' '.join(value.split())
	photos_in = body.get('photos') or {}
	if not isinstance(photos_in, dict) or any(k not in IMAGES for k in photos_in):
		raise GrocyError('photos takes front, ingredients and nutrition')
	if not photos_in.get('front'):
		raise GrocyError('A front photo of the package, taken now, is needed')
	photos = {k: clean_photo(v, k) for k, v in photos_in.items() if v}
	lang = _text(body.get('lang')).lower() or 'en'
	if not re.fullmatch(r'[a-z]{2}', lang):
		raise GrocyError('lang must be a two-letter language code, like en')
	return {'barcode': code, 'fields': fields, 'photos': photos, 'lang': lang}


def send(db, config, product_id: int, request: dict, client: Client, user_id: int) -> dict:
	"""Sends OFF what it lacks of the request, and records how it went. Raises GrocyError (409) when there's
	nothing left to send, and OffError when OFF can't be read first (recorded as failed)."""
	code, host = request['barcode'], client.host
	try:
		off = client.product(code)
	except OffError as ex:
		record(db, product_id, code, 'failed', host, user_id, error=str(ex))
		raise
	lacks_fields, lacks_images = missing(off)
	sent_fields, sent_images = already_sent(db, code, host)
	fields = {f: v for f, v in request['fields'].items() if f in lacks_fields and sent_fields.get(f) != v}
	photos = {k: v for k, v in request['photos'].items() if k in lacks_images and k not in sent_images}
	skipped = sorted((set(request['fields']) - set(fields)) | (set(request['photos']) - set(photos)))
	if not fields and not photos:
		raise GrocyError('Open Food Facts already has all of that' if off is not None else
			'That was sent to Open Food Facts already', 409)
	if off is None and 'product_name' not in fields and not sent_fields.get('product_name'):
		raise GrocyError('A new product needs its name, as printed on the package')

	sent = {}
	# A product OFF doesn't know is written even with no fields left (its name went before, but OFF lost it);
	# one Basil already made there, whose photos are all that's left, isn't written again
	if fields or (off is None and not sent_fields.get('product_name')):
		sent = {**fields, **({'lang': request['lang'], 'lc': request['lang']} if off is None else {})}
		try:
			client.write(code, sent, user_id)
		except OffError as ex:
			record(db, product_id, code, 'failed', host, user_id, fields=sent, images={}, error=str(ex))
			raise
	images, errors = {}, []
	for field in IMAGES:
		if field not in photos:
			continue
		try:
			images[field] = client.upload(code, field, *photos[field], user_id)
		except OffError as ex:
			errors.append(str(ex))
	status = 'partial' if errors else 'sent'
	row = record(db, product_id, code, status, host, user_id, fields=sent, images=images, error='; '.join(errors) or None)
	return {'id': row, 'status': status, 'barcode': code, 'server': host, 'created': off is None,
		'fields': sent, 'images': sorted(images), 'skipped': skipped, 'error': '; '.join(errors) or None}


def decline(db, config, product_id: int, code: str | None, user_id: int) -> list[str]:
	"""Records "Not this one" for one barcode, or every one the product has. Returns the barcodes."""
	codes = barcodes(db, product_id)
	if code is not None:
		if code not in codes:
			raise GrocyError(f"{code or 'That'} isn't one of this product's barcodes that Open Food Facts could know")
		codes = [code]
	if not codes:
		raise GrocyError('This product has no barcode Open Food Facts could know')
	host = server(config)
	for c in codes:
		record(db, product_id, c, 'declined', host, user_id)
	return codes
