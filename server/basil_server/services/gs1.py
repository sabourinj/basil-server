"""GS1 2D codes: the QR codes (GS1 Digital Link) and Data Matrix codes that are replacing UPCs on packages
(GS1 US "Sunrise 2027"). Products carry both for years, so a plain UPC still works exactly as before.

Two kinds are read:

* **Digital Link**: an http(s) address, on any domain (the brand's own too, not only id.gs1.org), whose path
  holds `/01/` and the 14-digit GTIN: `https://id.gs1.org/01/09506000134352/10/ABC?17=270131`. The path may also
  hold `/10/` (lot) and `/21/` (serial), and the query `17` (expiry), `15` (best before), `16` (sell by) and `11`
  (produced).
* **Element strings**, as a Data Matrix (or GS1 QR code) holds them: `]d2` (or `]Q3`, `]C1`, `]e0`) or a
  leading GS, then `01` and the GTIN, then more fields. Variable-length fields end at a GS (ASCII 29), or at the
  end of the text when a scanner drops it. Plain text starting `01` and 14 digits, and the bracketed form
  `(01)...(17)...`, are read too.

The GTIN must pass its check digit. Anything else, such as a marketing QR code, is not GS1: parse() gives None.

The GTIN comes back in the form Basil stores a barcode: without the leading zeros of its 14 digits, down to
UPC-A (12), EAN-13 or EAN-8. Stored barcodes may hold another of those forms, so matching one tries them all
(barcode_forms). Dates are YYMMDD: day 00 is the month's last day, and the century follows GS1's sliding
window around today.

The same reader exists in basil-web (gs1.js) and basil-android (Gs1Code.kt), so the apps read codes offline
and on grocy. The hub's contract/gs1_cases.json holds the cases all three must agree on.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from urllib.parse import unquote, urlsplit

from .variable_measure import check_digit_ok

GS = '\x1d'
# Element strings' AIs whose length is fixed, by their first two digits: the AI and its data together
# (GS1 General Specifications, the predefined length table). Every other field runs to a GS.
FIXED = {'00': 20, '01': 16, '02': 16, '03': 16, '04': 18, '11': 8, '12': 8, '13': 8, '14': 8, '15': 8,
	'16': 8, '17': 8, '18': 8, '19': 8, '20': 4, '31': 10, '32': 10, '33': 10, '34': 10, '35': 10, '36': 10, '41': 16}
DATES = {'17': 'expiry', '15': 'best_before', '16': 'sell_by', '11': 'produced'}
TEXTS = {'10': 'lot', '21': 'serial'}
SYMBOLOGY = re.compile(r'^\](d2|Q3|C1|e0)')
GTIN = re.compile(r'^[0-9]{14}$')
URL = re.compile(r'^https?://', re.I)


def parse(code: str, today: date | None = None) -> dict | None:
	"""{gtin, expiry, best_before, sell_by, produced, lot, serial, due} for a GS1 code, or None for any other
	code. Dates are ISO strings or None; due is the expiry, else the best before, else the sell by."""
	code = code or ''
	fields = _digital_link(code) if URL.match(code.strip()) else _element_string(code)
	if not fields or not GTIN.match(fields.get('01', '')) or not check_digit_ok(fields['01']):
		return None
	today = today or date.today()
	out = {'gtin': short_gtin(fields['01'])}
	for ai, key in DATES.items():
		out[key] = _date(fields.get(ai), today)
	for ai, key in TEXTS.items():
		out[key] = fields.get(ai) or None
	out['due'] = out['expiry'] or out['best_before'] or out['sell_by']
	return out


def gtin_of(code: str) -> str | None:
	"""The GTIN a GS1 code carries, as Basil stores it, or None for any other code."""
	found = parse(code)
	return found['gtin'] if found else None


def short_gtin(gtin14: str) -> str:
	"""A 14-digit GTIN without its padding: 00000096385074 is 96385074, 00012345678905 is 012345678905 (UPC-A),
	09506000134352 is 9506000134352 (EAN-13). One with an indicator digit (10012345678902) stays as it is."""
	if gtin14.startswith('000000'):
		return gtin14[6:]
	if gtin14.startswith('00'):
		return gtin14[2:]
	if gtin14.startswith('0'):
		return gtin14[1:]
	return gtin14


def barcode_forms(gtin: str) -> list[str]:
	"""Every form a stored barcode of this GTIN may take: UPC-A 012345678905 is also stored as its EAN-13
	0012345678905, or as the 14-digit GTIN."""
	g14 = gtin.rjust(14, '0')
	forms = [g14[i:] for i in (0, 1, 2) if i == 0 or g14[:i] == '0' * i]
	if g14.startswith('000000'):
		forms.append(g14[6:])
	return forms


def _digital_link(code: str) -> dict | None:
	try:
		url = urlsplit(code.strip())
	except ValueError:
		return None
	parts = [unquote(p) for p in url.path.split('/')]
	fields: dict[str, str] = {}
	for i, part in enumerate(parts):
		if part == '01' and i + 1 < len(parts) and GTIN.match(parts[i + 1]):
			rest = parts[i:]
			for key, value in zip(rest[0::2], rest[1::2]):
				fields.setdefault(key, value)
			break
	if '01' not in fields:
		return None
	for pair in url.query.split('&'):
		key, _, value = pair.partition('=')
		if key in DATES:
			fields.setdefault(key, unquote(value))
	return fields


def _element_string(code: str) -> dict | None:
	text = code.strip(' \r\n\t')
	if text.startswith('('):
		return _bracketed(text)
	symbology = SYMBOLOGY.match(text)
	if symbology:
		text = text[symbology.end():]
	text = text.lstrip(GS)
	if not text.startswith('01') or not GTIN.match(text[2:16]):
		return None
	fields: dict[str, str] = {}
	i = 0
	while i < len(text):
		if text[i] == GS:
			i += 1
			continue
		length = FIXED.get(text[i:i + 2])
		if length:
			fields.setdefault(text[i:i + 2], text[i + 2:i + length])
			i += length
			continue
		end = text.find(GS, i)
		end = len(text) if end < 0 else end
		ai = text[i:i + 2]
		if ai in TEXTS:
			fields.setdefault(ai, text[i + 2:end])
		i = end
	return fields


def _bracketed(text: str) -> dict | None:
	fields: dict[str, str] = {}
	pos = 0
	for m in re.finditer(r'\((\d{2,4})\)([^(]*)', text):
		if m.start() != pos:
			return None
		fields.setdefault(m.group(1), m.group(2))
		pos = m.end()
	return fields if pos == len(text) else None


def _date(value: str | None, today: date) -> str | None:
	"""YYMMDD as an ISO date: day 00 is the month's last day, and the century is the one that puts the year
	within 49 years before or 50 after today (GS1's sliding window). None if it isn't a date."""
	if not value or not re.match(r'^[0-9]{6}$', value):
		return None
	yy, month, day = int(value[:2]), int(value[2:4]), int(value[4:])
	century = today.year // 100 * 100
	diff = yy - today.year % 100
	year = century + yy + (-100 if diff >= 51 else 100 if diff <= -50 else 0)
	if not 1 <= month <= 12:
		return None
	last = calendar.monthrange(year, month)[1]
	if day == 0:
		day = last
	if day > last:
		return None
	return date(year, month, day).isoformat()
