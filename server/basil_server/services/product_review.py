"""Recently added (migration 9034): the products made since someone last looked them over, so a household
notices bad data from scans, AI and Basil Bulk (a brand baked into a name, the wrong group) and sees what the
others added. Who looks them over: admins and anyone with Manage on stock.

Every product gets a basil_product_review row when it's made (a trigger, so no way of making one is missed).
The request that made it fills in who and how they were connected (record): the paired device whose key it
was, else the key's name, else Basil Web for a signed-in session. Marking products reviewed (from the list,
or by saving a fix to one there) takes them off the list for everyone, in every app.
"""

from __future__ import annotations

from ..db import Database
from ..errors import GrocyError
from .recipe_requests import _names

# Import from Grocy, like migration 9034: the last 30 days' products wait, older ones count as looked over
BACKLOG_DAYS = 30
MAX_IDS = 1000

DEVICE_NAMES = {'capture': 'Basil Capture', 'bulk': 'Basil Bulk'}


def via(ctx) -> str | None:
	"""How the caller is connected, as the list says it: "Basil Capture · Kitchen", a phone key's name, Basil Web."""
	if ctx.auth == 'key':
		key = ctx.db.one('SELECT id, description FROM api_keys WHERE api_key = ?', [ctx.key]) if ctx.key else None
		if key is None:
			return None
		device = ctx.db.one('SELECT name, kind FROM basil_devices WHERE api_key_id = ? ORDER BY id LIMIT 1', [key['id']])
		if device:
			kind = DEVICE_NAMES.get(device['kind'], 'A device')
			return f"{kind} · {device['name']}" if device.get('name') else kind
		return (key.get('description') or '').strip() or 'An API key'
	if ctx.auth == 'session':
		return 'Basil Web'
	if ctx.auth == 'ingress':
		return 'Home Assistant'
	return None


def record(ctx, product_id) -> None:
	"""Puts the caller's name and connection on a product it just made."""
	ctx.db.execute('UPDATE basil_product_review SET created_by = ?, created_via = ? WHERE product_id = ?',
		[ctx.user_id, via(ctx), product_id])


# A parent product (no_own_stock) is a heading over its children, made to group them, never scanned or
# bought itself: there's nothing to look over, so it never waits. One made a parent later drops off, and
# comes back, if still not looked over, should it stop being one.
# A leftover is made from a meal, named after it and deleted once it's eaten: nothing to look over either.
# Nor is produce from the apps' produce picker (by name or the PLU code on its sticker): it's named from the
# IFPS list and has its PLU as a barcode, 4 digits or 9 and 4 for organic (web's produce.js reads PLU
# barcodes the same way). Any product with such a barcode is produce; one given a PLU later drops off too.
PLU = "(b.barcode GLOB '[0-9][0-9][0-9][0-9]' OR b.barcode GLOB '9[0-9][0-9][0-9][0-9]')"
NOT_PRODUCE = f'NOT EXISTS (SELECT 1 FROM product_barcodes b WHERE b.product_id = p.id AND {PLU})'
WAITS = f'r.reviewed IS NULL AND COALESCE(p.no_own_stock, 0) = 0 AND COALESCE(p.leftover, 0) = 0 AND {NOT_PRODUCE}'


def count(db: Database) -> int:
	return db.scalar('SELECT COUNT(*) FROM basil_product_review r JOIN products p ON p.id = r.product_id '
		f'WHERE {WAITS}') or 0


def waiting(db: Database) -> list[dict]:
	"""The products waiting to be looked over, newest first, with the fields the list can fix."""
	rows = db.query('''SELECT p.id, p.name, p.brand, p.product_group_id, p.location_id, p.picture_file_name, p.active,
			r.created, r.created_by, r.created_via
		FROM basil_product_review r JOIN products p ON p.id = r.product_id
		WHERE ''' + WAITS + '''
		ORDER BY r.created DESC, p.id DESC''')
	names = _names(db) if any(r['created_by'] for r in rows) else {}
	for r in rows:
		r['active'] = bool(r['active'])
		r['created_by_name'] = names.get(r['created_by']) if r['created_by'] else None
	return rows


def clean_ids(body: dict) -> list[int] | None:
	"""The products a request marks reviewed: {"product_ids": [...]}, or None for {"all": true}."""
	if body.get('all') is True:
		return None
	ids = body.get('product_ids')
	if not isinstance(ids, list) or not ids:
		raise GrocyError('Send {"product_ids": [1, 2]} or {"all": true}')
	if len(ids) > MAX_IDS:
		raise GrocyError(f'At most {MAX_IDS} products at a time')
	if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
		raise GrocyError('product_ids must be product ids')
	return ids


def mark_reviewed(db: Database, user_id: int, ids: list[int] | None) -> int:
	"""Marks products reviewed (None: every one waiting). Returns how many were waiting."""
	sql = "UPDATE basil_product_review SET reviewed = datetime('now', 'localtime'), reviewed_by = ? WHERE reviewed IS NULL"
	if ids is None:
		return db.execute(sql, [user_id]).rowcount
	marks = ','.join('?' for _ in ids)
	return db.execute(f'{sql} AND product_id IN ({marks})', [user_id, *ids]).rowcount


def backfill(db: Database) -> None:
	"""Rows for products copied in with the triggers set aside (Import from Grocy), as migration 9034 does."""
	db.execute(f'''INSERT OR IGNORE INTO basil_product_review (product_id, created, reviewed)
		SELECT id, COALESCE(row_created_timestamp, datetime('now', 'localtime')),
			CASE WHEN row_created_timestamp >= datetime('now', 'localtime', '-{BACKLOG_DAYS} days') THEN NULL
				ELSE datetime('now', 'localtime') END
		FROM products''')
