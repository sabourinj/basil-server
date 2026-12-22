"""Store labels: the barcodes a deli, meat or bakery counter prints on each package it weighs, with the
package's price (or weight) inside. GS1 calls them variable-measure codes. Every package of the same item
has a different barcode, so matching them exactly, as grocy does, makes each package look like a new
product. Only the item matters here: the price or weight inside is left alone.

Two layouts are read, the US standards (GS1 US):

* UPC-A starting with 2: `2 IIIII ......`, a 5-digit item number, then the price or weight and the check
  digit (216382322269: item 16382). Scanners that read UPC-A as EAN-13 send it with a leading 0, which is
  the same code.
* EAN-13 starting with 20 to 29: `2X IIIII ......` (2075124005499: item 75124).

The item is the part every package shares: the first 6 digits of the UPC-A, or the first 7 of the EAN-13.
Scanning a code finds the product whose barcode has the same item (StockService.product_id_from_barcode),
and the public catalogs aren't asked about these codes, since only the store knows them.
"""

from __future__ import annotations

import re

DIGITS = re.compile(r'^[0-9]+$')


def check_digit_ok(code: str) -> bool:
	"""Whether a UPC/EAN's last digit is its GS1 check digit."""
	body, check = code[:-1], int(code[-1])
	total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
	return (10 - total % 10) % 10 == check


def item(code: str) -> str | None:
	"""The digits every package of a store label's item shares (216382 for 216382322269), or None for any
	other code."""
	c = (code or '').strip()
	if not DIGITS.match(c):
		return None
	if len(c) == 13 and c.startswith('02'):
		c = c[1:]  # UPC-A read as EAN-13
	if len(c) == 12 and c[0] == '2' and check_digit_ok(c):
		return c[:6]
	if len(c) == 13 and c[0] == '2' and check_digit_ok(c):
		return c[:7]
	return None


def is_store_label(code: str) -> bool:
	return item(code) is not None


def find(db, code: str, exclude_product_id: int | None = None) -> dict | None:
	"""The newest product_barcodes row holding another package of the same item as code, or None.
	exclude_product_id leaves that product's barcodes out."""
	key = item(code)
	if key is None:
		return None
	rows = db.query('SELECT * FROM product_barcodes WHERE barcode LIKE ? OR barcode LIKE ? ORDER BY id DESC',
		[key + '%', '0' + key + '%'])
	for row in rows:
		if item(row['barcode']) == key and row['product_id'] != exclude_product_id:
			return row
	return None
