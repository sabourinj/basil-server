"""Item codes and labels for custom entities, library style (migration 9015).

Each item (userobject) can carry one code of its own, unique across every entity, so scanning its label
finds it wherever it lives:

* An entity with a code prefix numbers its new items: prefix "BK" gives BK-0001, BK-0002... A number
  already taken (by another item, or as a product's barcode) is skipped.
* Any item can take a pre-printed sticker's code instead: whatever the sticker holds, as long as nothing
  else has it. Codes starting grcy: are grocy's own labels and can't be given by hand.
* grocy's batteries, converted on import, keep their old label's code, grcy:b:<battery id>.

The label: the fields ticked "on label" (userfields.on_label), in field order. The first one with a value
is the label's name, the rest are lines under it. With none ticked, the entity's first single-line text
field is the name. The code prints as the 2D code and as readable text under it (code_text, which the
brotherql_grocylabels add-on prints).
"""

from __future__ import annotations

import json
import re

from ..errors import GrocyError
from . import people_field

PREFIX = re.compile(r'^[A-Z0-9]{1,8}$')
# A sticker's code: printable, no spaces, and short enough for a label
CODE = re.compile(r'^[\x21-\x7e]{1,64}$')
# Field types that don't make sense as words on a label
NOT_ON_LABEL = ('file', 'image')
LINE_MAX = 60


def clean_prefix(value) -> str | None:
	"""An entity's code prefix, checked: "bk-" becomes "BK"; empty turns automatic codes off."""
	if value is None:
		return None
	text = str(value).strip().rstrip('-').upper()
	if not text:
		return None
	if not PREFIX.match(text):
		raise GrocyError('A code prefix is 1 to 8 letters or digits, like BK')
	return text


def clean_next(value) -> int:
	try:
		n = int(value)
	except (TypeError, ValueError):
		raise GrocyError('The next code number must be a whole number')
	if n < 1:
		raise GrocyError('The next code number must be 1 or more')
	return n


def format_code(prefix: str, number: int) -> str:
	return f'{prefix}-{number:04d}'


def prefix_issued(db, entity_id, prefix: str) -> bool:
	"""Whether any item of the entity has been numbered under prefix (BK-...): labels are out with it."""
	head = f'{prefix}-'
	return db.one('SELECT 1 FROM basil_item_codes c JOIN userobjects o ON o.id = c.userobject_id '
		'WHERE o.userentity_id = ? AND substr(c.code, 1, ?) = ?', [int(entity_id), len(head), head]) is not None


def check_prefix_change(db, entity: dict, body: dict):
	"""An entity's prefix is fixed once a label numbered with it is issued: changing or clearing it would
	leave one list's labels with two prefixes. The next number can still change."""
	if 'code_prefix' not in body:
		return
	old = entity.get('code_prefix')
	if old and body['code_prefix'] != old and prefix_issued(db, entity['id'], old):
		name = entity.get('caption') or entity['name']
		raise GrocyError(f'{name} has issued {old}- labels, so its code prefix can\'t change')


def code_of(db, object_id) -> str | None:
	row = db.one('SELECT code FROM basil_item_codes WHERE userobject_id = ?', [int(object_id)])
	return row['code'] if row else None


def codes(db) -> dict[int, str]:
	return {r['userobject_id']: r['code'] for r in db.query('SELECT code, userobject_id FROM basil_item_codes')}


def find(db, code: str) -> int | None:
	row = db.one('SELECT userobject_id FROM basil_item_codes WHERE code = ?', [code.strip()])
	return row['userobject_id'] if row else None


def _holder(db, code: str, object_id: int | None) -> str | None:
	"""What already has this code, in words, or None if it's free for object_id."""
	other = find(db, code)
	if other is not None and other != object_id:
		row = db.one('SELECT e.caption, e.name FROM userobjects o JOIN userentities e ON e.id = o.userentity_id WHERE o.id = ?', [other])
		where = (row.get('caption') or row.get('name')) if row else 'another list'
		return f'an item in {where}'
	if db.one('SELECT 1 FROM product_barcodes WHERE barcode = ? COLLATE NOCASE', [code]):
		return "a product's barcode"
	return None


def _entity(db, object_id) -> dict:
	row = db.one('SELECT e.* FROM userobjects o JOIN userentities e ON e.id = o.userentity_id WHERE o.id = ?', [int(object_id)])
	if row is None:
		raise GrocyError('Item not found', 404)
	return row


def _store(db, object_id: int, code: str):
	db.execute('DELETE FROM basil_item_codes WHERE userobject_id = ?', [object_id])
	db.insert('basil_item_codes', {'code': code, 'userobject_id': object_id})


def assign_next(db, object_id) -> str:
	"""Gives an item its entity's next numbered code (or returns the one it has)."""
	object_id = int(object_id)
	have = code_of(db, object_id)
	if have:
		return have
	entity = _entity(db, object_id)
	prefix = entity.get('code_prefix')
	if not prefix:
		raise GrocyError(f"{entity.get('caption') or entity['name']} has no code prefix, so its items aren't numbered. "
			'Set one in the list\'s settings, or scan a sticker.')
	n = int(entity.get('code_next') or 1)
	while _holder(db, format_code(prefix, n), object_id):
		n += 1
	code = format_code(prefix, n)
	_store(db, object_id, code)
	db.execute('UPDATE userentities SET code_next = ? WHERE id = ?', [n + 1, entity['id']])
	return code


def migrate_9016(db):
	"""Numbers the items that were in a list before it had a code prefix, once (migration 9016): every
	item without a code, in a list with a prefix, gets the list's next number, in the order the items
	were added. Items with a code (numbered, or a sticker's) keep it. Before this, only new items were
	numbered at once; older ones waited for a printed label or Give it a number."""
	entities = db.query("SELECT id FROM userentities WHERE IFNULL(code_prefix, '') != '' ORDER BY id")
	for entity in entities:
		rows = db.query('''SELECT o.id FROM userobjects o LEFT JOIN basil_item_codes c ON c.userobject_id = o.id
			WHERE o.userentity_id = ? AND c.code IS NULL ORDER BY o.id''', [entity['id']])
		for row in rows:
			assign_next(db, row['id'])


def assign_if_numbered(db, object_id):
	"""A new item in an entity with a prefix gets its code at once."""
	if _entity(db, object_id).get('code_prefix'):
		assign_next(db, object_id)


def set_code(db, object_id, code: str) -> str:
	"""Gives an item a code of your choosing, such as a pre-printed sticker's."""
	object_id = int(object_id)
	_entity(db, object_id)
	code = str(code).strip()
	if not CODE.match(code):
		raise GrocyError('A code is 1 to 64 letters, digits or symbols, with no spaces')
	if code.lower().startswith('grcy:'):
		raise GrocyError("Codes starting grcy: are grocy's own labels")
	holder = _holder(db, code, object_id)
	if holder:
		raise GrocyError(f'{code} is already {holder}', 409)
	_store(db, object_id, code)
	return code


def remove(db, object_id):
	db.execute('DELETE FROM basil_item_codes WHERE userobject_id = ?', [int(object_id)])


def _words(field: dict, value, db=None) -> str:
	if value is None or str(value).strip() == '':
		return ''
	text = str(value)
	if field.get('type') == people_field.TYPE and db is not None:
		text = people_field.names(db, text)  # who, not their ids
	if field.get('type') == 'checkbox':
		return (field.get('caption') or field['name']) if text in ('1', 'true') else ''
	if field.get('type') == 'link-with-title':
		try:
			got = json.loads(text)
			text = got.get('title') or got.get('link') or ''
		except (ValueError, AttributeError):
			pass
	text = ' '.join(text.split())
	return text if len(text) <= LINE_MAX else text[:LINE_MAX - 1].rstrip() + '…'


def label(db, object_id) -> tuple[str, list[str]]:
	"""An item's label: its name and the lines under it."""
	entity = _entity(db, object_id)
	fields = db.query('SELECT id, name, caption, type, on_label FROM userfields WHERE entity = ? '
		'ORDER BY sort_number, name COLLATE NOCASE', [f"userentity-{entity['name']}"])
	values = {r['field_id']: r['value'] for r in db.query(
		'SELECT field_id, value FROM userfield_values WHERE object_id = ?', [str(object_id)])}
	ticked = [f for f in fields if f.get('on_label') and f.get('type') not in NOT_ON_LABEL]
	if not ticked:
		ticked = [f for f in fields if f.get('type') == 'text-single-line'][:1]
	words = [w for w in (_words(f, values.get(f['id']), db) for f in ticked) if w]
	name = words[0] if words else (entity.get('caption') or entity['name'])
	return name, words[1:]
