"""Looking up a barcode Basil doesn't know in the public catalogs Basil's apps use: Open Food Facts, then
Open Products Facts, then UPCitemdb. The first that knows it wins.

This only finds what the catalogs say. The app that asked then adds the product its own way (its
group, unit and picture), as it always has. grocy's /stock/barcodes/external-lookup is separate and
unchanged: it asks Open Food Facts alone and creates the product itself.

An admin can turn it off on the admin page (`barcode_lookup` in basil-settings.json; on unless set
false), and then clients add unknown barcodes by hand.
"""

from __future__ import annotations

import re

import httpx

from ..config import VERSION

USER_AGENT = f'BasilServer/{VERSION} (+https://github.com/sabourinj/basil-server)'
TIMEOUT = 10
OFF_FIELDS = 'product_name,product_name_en,generic_name,brands,categories,quantity,image_front_small_url,image_url'
# EAN-8 to GTIN-14, and the 6-digit UPC-E
BARCODE = re.compile(r'^[0-9]{6,14}$')


def enabled(config) -> bool:
	return config.server_settings().get('barcode_lookup', True) is not False


def valid_barcode(code: str) -> bool:
	return bool(BARCODE.match(code))


def _text(value) -> str:
	return str(value or '').strip()


def _open_facts(client: httpx.Client, host: str, source: str, code: str) -> dict | None:
	res = client.get(f'https://{host}/api/v2/product/{code}.json', params={'fields': OFF_FIELDS})
	if res.status_code == 404:
		return None
	res.raise_for_status()
	data = res.json()
	product = data.get('product') or {}
	if data.get('status') != 1:
		return None
	name = next((n for n in (_text(product.get(k)) for k in ('product_name', 'product_name_en', 'generic_name')) if n), '')
	if not name:
		return None
	quantity = _text(product.get('quantity'))
	return {
		'source': source,
		'name': name,
		'brand': _text(product.get('brands')),
		'categories': _text(product.get('categories')),
		'notes': f'Package: {quantity}' if quantity else '',
		'image_url': _text(product.get('image_front_small_url') or product.get('image_url')),
	}


def _upcitemdb(client: httpx.Client, code: str) -> dict | None:
	res = client.get('https://api.upcitemdb.com/prod/trial/lookup', params={'upc': code})
	if res.status_code == 404:
		return None
	res.raise_for_status()
	items = res.json().get('items') or []
	item = items[0] if items else {}
	title = _text(item.get('title'))
	if not title:
		return None
	size = _text(item.get('size'))
	image = next((u for u in item.get('images') or [] if re.match(r'^https?://', str(u), re.I)), '')
	return {
		'source': 'upcitemdb',
		'name': title,
		'brand': _text(item.get('brand')),
		'categories': ' '.join(x for x in (_text(item.get('category')), _text(item.get('description'))) if x),
		'notes': f'Size: {size}' if size else '',
		'image_url': image,
	}


def lookup(code: str, client: httpx.Client | None = None) -> tuple[dict | None, bool]:
	"""(what a catalog knows, None if none does; whether every catalog that didn't know it failed to answer)."""
	own = client is None
	client = client or httpx.Client(timeout=TIMEOUT, headers={'User-Agent': USER_AGENT}, follow_redirects=True)
	failures = 0
	sources = (
		lambda: _open_facts(client, 'world.openfoodfacts.org', 'openfoodfacts', code),
		lambda: _open_facts(client, 'world.openproductsfacts.org', 'openproductsfacts', code),
		lambda: _upcitemdb(client, code),
	)
	try:
		for source in sources:
			try:
				hit = source()
			except (httpx.HTTPError, ValueError):
				failures += 1
				continue
			if hit:
				hit['barcode'] = code
				return hit, False
		return None, failures == len(sources)
	finally:
		if own:
			client.close()
