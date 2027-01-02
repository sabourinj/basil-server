"""External barcode lookup. Port of grocy's OpenFoodFactsBarcodeLookupPlugin and
StockService::ExternalBarcodeLookup.

The network calls run outside any database transaction; only saving the found product does.
"""

from __future__ import annotations

import base64
import re
from urllib.parse import urlparse

import httpx

from ..config import DEFAULT_USER_AGENT
from ..errors import GrocyError
from . import product_review, variable_measure
from .files import FilesService

USER_AGENT = DEFAULT_USER_AGENT  # callers pass config.off_user_agent, with the admin's contact email
REQUIRED = ('name', 'location_id', 'qu_id_purchase', 'qu_id_stock', '__qu_factor_purchase_to_stock', '__barcode')


def open_food_facts(barcode: str, locale: str, locations: list[dict], quantity_units: list[dict], user_settings: dict,
		user_agent: str = USER_AGENT) -> dict | None:
	localized = 'product_name_' + (locale or 'en')[:2]
	code = re.sub(r'[^0-9]', '', barcode)
	try:
		res = httpx.get(f'https://world.openfoodfacts.org/api/v2/product/{code}',
			params={'fields': f'product_name,image_url,{localized}'}, headers={'User-Agent': user_agent}, timeout=15)
	except httpx.HTTPError as ex:
		raise GrocyError(f'Barcode lookup failed: {ex}')
	if res.status_code == 404:
		return None
	try:
		data = res.json()
	except ValueError:
		return None
	if data.get('status') != 1:
		return None

	product = data.get('product') or {}
	location_id = locations[0]['id'] if locations else None
	if str(user_settings.get('product_presets_location_id')) != '-1':
		location_id = int(user_settings['product_presets_location_id'])
	qu_id = quantity_units[0]['id'] if quantity_units else None
	if str(user_settings.get('product_presets_qu_id')) != '-1':
		qu_id = int(user_settings['product_presets_qu_id'])

	return {
		'name': product.get(localized) or product.get('product_name'),
		'location_id': location_id,
		'qu_id_purchase': qu_id,
		'qu_id_stock': qu_id,
		'__qu_factor_purchase_to_stock': 1,
		'__barcode': barcode,
		'__image_url': product.get('image_url') or '',
	}


PLUGINS = {
	'OpenFoodFactsBarcodeLookupPlugin': open_food_facts,
}


def validate(output: dict, locations: list[dict], quantity_units: list[dict]):
	for prop in REQUIRED:
		if prop not in output:
			raise GrocyError(f'Plugin output does not provide needed property {prop}')
	if output['location_id'] not in {l['id'] for l in locations}:
		raise GrocyError(f"Provided location_id ({output['location_id']}) is not a valid location id")
	qu_ids = {q['id'] for q in quantity_units}
	if output['qu_id_purchase'] not in qu_ids:
		raise GrocyError(f"Provided qu_id_purchase ({output['qu_id_purchase']}) is not a valid quantity unit id")
	if output['qu_id_stock'] not in qu_ids:
		raise GrocyError(f"Provided qu_id_stock ({output['qu_id_stock']}) is not a valid quantity unit id")
	if not output['__qu_factor_purchase_to_stock']:
		raise GrocyError('Provided __qu_factor_purchase_to_stock is empty or not a number')


def lookup(ctx, barcode: str) -> dict | None:
	name = ctx.config['STOCK_BARCODE_LOOKUP_PLUGIN']
	if not name:
		raise GrocyError('No barcode lookup plugin defined')
	plugin = PLUGINS.get(name)
	if plugin is None:
		raise GrocyError(f'Plugin {name} was not found')
	if variable_measure.is_store_label(barcode):
		return None  # a store's own label: no catalog knows it
	locations = ctx.db.query('SELECT * FROM locations WHERE active = 1')
	units = ctx.db.query('SELECT * FROM quantity_units WHERE active = 1')
	output = plugin(barcode, ctx.config['DEFAULT_LOCALE'], locations, units, ctx.users.get_settings(),
		user_agent=ctx.config.off_user_agent)
	if output is not None:
		validate(output, locations, units)
	return output


def fetch_image(url: str, user_agent: str = USER_AGENT) -> tuple[bytes, str] | None:
	"""(bytes, extension) for an http(s) or data: image URL, or None. The URL is Open Food Facts' picture."""
	try:
		if re.match(r'^https?://', url):
			res = httpx.get(url, headers={'User-Agent': user_agent}, timeout=15, follow_redirects=True)
			res.raise_for_status()
			ext = urlparse(url).path.rsplit('.', 1)[-1] if '.' in urlparse(url).path.rsplit('/', 1)[-1] else ''
			if not ext and res.headers.get('content-type'):
				ext = res.headers['content-type'].split('/')[-1].split('+')[0].split(';')[0]
			return (res.content, ext) if ext and res.content else None
		m = re.match(r'data:image/(\w+?);base64,([A-Za-z0-9+/]*={0,2})$', url)
		if m:
			return base64.b64decode(m[2]), m[1]
	except Exception:
		return None
	return None


def save_found_product(ctx, output: dict, image: tuple[bytes, str] | None, files: FilesService) -> dict:
	# A name another product has is fine (migration 9037): two brands' "Black Cherry Yogurt", told apart
	# by their barcodes
	db = ctx.db
	product = {k: v for k, v in output.items() if not k.startswith('__')}
	if image:
		file_name = f"{output['__barcode']}.{image[1]}"
		p = files.path('productpictures', file_name)
		p.write_bytes(image[0])
		product['picture_file_name'] = file_name

	product_id = db.insert('products', product)
	product_review.record(ctx, product_id)
	db.insert('product_barcodes', {'product_id': product_id, 'barcode': output['__barcode']})
	if output['qu_id_stock'] != output['qu_id_purchase']:
		db.insert('quantity_unit_conversions', {
			'product_id': product_id, 'from_qu_id': output['qu_id_purchase'], 'to_qu_id': output['qu_id_stock'],
			'factor': output['__qu_factor_purchase_to_stock'],
		})
	output = dict(output)
	output['id'] = product_id
	return output
