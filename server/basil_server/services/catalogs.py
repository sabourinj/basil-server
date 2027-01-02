"""Looking up a barcode Basil doesn't know in the public catalogs Basil's apps use: Open Food Facts, Open
Products Facts and UPCitemdb. They're asked in the admin's order, skipping any the admin turned off, and
the first that knows the barcode wins.

This only finds what the catalogs say. The app that asked then adds the product its own way (its
group, unit and picture), as it always has. grocy's /stock/barcodes/external-lookup is separate and
unchanged: it asks Open Food Facts alone and creates the product itself.

The admin page sets the order and turns each catalog on or off: `barcode_providers` in
basil-settings.json, `[{"id": "openfoodfacts", "on": true}, ...]`. Before 0.6.1 there was one switch,
`barcode_lookup` (on unless set false); without `barcode_providers`, that means every catalog on in the
order above, or every one off. With every catalog off, clients add unknown barcodes by hand.

A store's own label from a deli or meat counter (services/variable_measure.py) is never sent to a catalog: only the store knows it.
"""

from __future__ import annotations

import re

import httpx

from ..config import DEFAULT_USER_AGENT
from . import variable_measure

# UPCitemdb gets this one; Open Food Facts and Open Products Facts get the server's own, with the admin's contact
# email (Config.off_user_agent), as OFF asks
USER_AGENT = DEFAULT_USER_AGENT
TIMEOUT = 10
OFF_FIELDS = 'product_name,product_name_en,generic_name,brands,categories,quantity,image_front_small_url,image_url'
# EAN-8 to GTIN-14, and the 6-digit UPC-E
BARCODE = re.compile(r'^[0-9]{6,14}$')


# id -> name, in the order a new install asks them
PROVIDERS = {
	'openfoodfacts': 'Open Food Facts',
	'openproductsfacts': 'Open Products Facts',
	'upcitemdb': 'UPCitemdb',
}


def providers(config) -> list[dict]:
	"""Every catalog, in the admin's order: [{"id", "name", "on"}]."""
	settings = config.server_settings()
	saved = settings.get('barcode_providers')
	all_on = settings.get('barcode_lookup', True) is not False
	listed = []
	if isinstance(saved, list):
		for p in saved:
			if isinstance(p, dict) and p.get('id') in PROVIDERS and p['id'] not in {x['id'] for x in listed}:
				listed.append({'id': p['id'], 'on': p.get('on') is not False})
	else:
		listed = [{'id': pid, 'on': all_on} for pid in PROVIDERS]
	# A catalog added in a later version goes last, on
	listed += [{'id': pid, 'on': True} for pid in PROVIDERS if pid not in {x['id'] for x in listed}]
	return [{'id': p['id'], 'name': PROVIDERS[p['id']], 'on': p['on']} for p in listed]


def clean_providers(value) -> list[dict]:
	"""An admin's [{"id", "on"}] for barcode_providers, checked. Catalogs it leaves out go last, off."""
	if not isinstance(value, list):
		raise ValueError('barcode_providers must be a list of {"id", "on"}')
	out = []
	for p in value:
		if not isinstance(p, dict) or p.get('id') not in PROVIDERS or not isinstance(p.get('on'), bool):
			raise ValueError(f'barcode_providers: each needs an id ({", ".join(PROVIDERS)}) and on: true or false')
		if p['id'] in {x['id'] for x in out}:
			raise ValueError(f'barcode_providers lists {p["id"]} twice')
		out.append({'id': p['id'], 'on': p['on']})
	return out + [{'id': pid, 'on': False} for pid in PROVIDERS if pid not in {x['id'] for x in out}]


def enabled(config) -> bool:
	"""Whether any catalog is on."""
	return any(p['on'] for p in providers(config))


def valid_barcode(code: str) -> bool:
	return bool(BARCODE.match(code))


def _text(value) -> str:
	return str(value or '').strip()


def _open_facts(client: httpx.Client, host: str, source: str, code: str, user_agent: str | None) -> dict | None:
	res = client.get(f'https://{host}/api/v2/product/{code}.json', params={'fields': OFF_FIELDS},
		headers={'User-Agent': user_agent or USER_AGENT})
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
	res = client.get('https://api.upcitemdb.com/prod/trial/lookup', params={'upc': code}, headers={'User-Agent': USER_AGENT})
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


def lookup(code: str, client: httpx.Client | None = None, order: list[str] | None = None,
		user_agent: str | None = None) -> tuple[dict | None, bool]:
	"""(what a catalog knows, None if none does; whether every catalog that didn't know it failed to answer).
	order: the catalogs' ids to ask, in order (providers() gives the admin's); all of them if left out.
	user_agent: what Open Food Facts and Open Products Facts are told (config.off_user_agent)."""
	if variable_measure.is_store_label(code):
		# Only the store knows its own labels
		return None, False
	own = client is None
	client = client or httpx.Client(timeout=TIMEOUT, headers={'User-Agent': USER_AGENT}, follow_redirects=True)
	failures = 0
	ask = {
		'openfoodfacts': lambda: _open_facts(client, 'world.openfoodfacts.org', 'openfoodfacts', code, user_agent),
		'openproductsfacts': lambda: _open_facts(client, 'world.openproductsfacts.org', 'openproductsfacts', code, user_agent),
		'upcitemdb': lambda: _upcitemdb(client, code),
	}
	sources = [ask[pid] for pid in (list(PROVIDERS) if order is None else order) if pid in ask]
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
		return None, bool(sources) and failures == len(sources)
	finally:
		if own:
			client.close()
