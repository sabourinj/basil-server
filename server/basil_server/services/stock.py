"""Stock and shopping list logic. Port of grocy's StockService."""

from __future__ import annotations

from ..db import Database, uniqid
from ..errors import GrocyError
from . import auto_add, gs1, labels, product_review, variable_measure
from .common import EPSILON, days_from_today, now, php_bool, today

TRANSACTION_TYPE_CONSUME = 'consume'
TRANSACTION_TYPE_INVENTORY_CORRECTION = 'inventory-correction'
TRANSACTION_TYPE_PRODUCT_OPENED = 'product-opened'
TRANSACTION_TYPE_PURCHASE = 'purchase'
TRANSACTION_TYPE_SELF_PRODUCTION = 'self-production'
TRANSACTION_TYPE_STOCK_EDIT_NEW = 'stock-edit-new'
TRANSACTION_TYPE_STOCK_EDIT_OLD = 'stock-edit-old'
TRANSACTION_TYPE_TRANSFER_FROM = 'transfer_from'
TRANSACTION_TYPE_TRANSFER_TO = 'transfer_to'

NEVER = '2999-12-31'


# ---------------------------------------------------------------------- module-level helpers

def compact_stock_entries(db: Database, product_id: int | None = None):
	"""Merges stock entries that differ only by stock_id (see the stock_splits view)."""
	if product_id is None:
		splits = db.query('SELECT * FROM stock_splits')
	else:
		splits = db.query('SELECT * FROM stock_splits WHERE product_id = ?', [product_id])

	for split in splits:
		with db.transaction():
			keep_stock_id = split['stock_id_to_keep']
			for stock_id in str(split['stock_id_group']).split(','):
				if stock_id != keep_stock_id:
					db.execute('UPDATE stock SET stock_id = ? WHERE stock_id = ?', [keep_stock_id, stock_id])
					db.execute('UPDATE stock_log SET stock_id = ? WHERE stock_id = ?', [keep_stock_id, stock_id])
			for entry_id in str(split['id_group']).split(','):
				if int(entry_id) != int(split['id_to_keep']):
					db.execute('DELETE FROM stock WHERE id = ?', [int(entry_id)])
				else:
					db.execute('UPDATE stock SET amount = ? WHERE id = ?', [split['total_amount'], int(entry_id)])


class StockService:
	def __init__(self, ctx):
		self.ctx = ctx
		self.db: Database = ctx.db
		self.config = ctx.config

	# ------------------------------------------------------------------ checks

	def product_exists(self, product_id) -> bool:
		return self.db.one('SELECT 1 FROM products WHERE id = ? AND active = 1', [product_id]) is not None

	def location_exists(self, location_id) -> bool:
		return self.db.one('SELECT 1 FROM locations WHERE id = ? AND active = 1', [location_id]) is not None

	def shopping_list_exists(self, list_id) -> bool:
		return self.db.one('SELECT 1 FROM shopping_lists WHERE id = ?', [list_id]) is not None

	def _require_product(self, product_id):
		if not self.product_exists(product_id):
			raise GrocyError('Product does not exist or is inactive')

	def _require_list(self, list_id):
		if not self.shopping_list_exists(list_id):
			raise GrocyError('Shopping list does not exist')

	def _log(self, **data) -> int:
		data.setdefault('user_id', self.ctx.user_id)
		return self.db.insert('stock_log', data)

	def _auto_add_missing(self):
		# The household's setting, whoever changed the stock (services/auto_add.py)
		rule = auto_add.settings(self.ctx.config, self.db)
		if rule['enabled'] and self.shopping_list_exists(rule['list_id']):
			self.add_missing_products_to_shopping_list(rule['list_id'])

	def _conversion(self, product_id, from_qu_id, to_qu_id):
		return self.db.one(
			'SELECT * FROM cache__quantity_unit_conversions_resolved WHERE product_id = ? AND from_qu_id = ? AND to_qu_id = ?',
			[product_id, from_qu_id, to_qu_id])

	# ------------------------------------------------------------------ reads

	def current_stock(self, where: str = '', args: list | None = None) -> list[dict]:
		rows = self.db.query('SELECT * FROM stock_current ' + where, args or [])
		if not rows:
			return []
		ids = sorted({r['product_id'] for r in rows})
		marks = ','.join('?' for _ in ids)
		products = {p['id']: p for p in self.db.query(f'SELECT * FROM products WHERE id IN ({marks})', ids)}
		seen, result = set(), []
		for r in rows:
			if r['product_id'] in seen:
				continue
			seen.add(r['product_id'])
			r['product'] = products.get(r['product_id'])
			result.append(r)
		return result

	def due_products(self, days: int = 5, exclude_overdue: bool = False, due_type: int = -1) -> list[dict]:
		where = "WHERE best_before_date <= date('now', ? || ' days')"
		args: list = [str(int(days))]
		if exclude_overdue:
			where += ' AND best_before_date >= date()'
		if due_type != -1:
			where += ' AND due_type = ?'
			args.append(int(due_type))
		return self.current_stock(where, args)

	def missing_products(self) -> list[dict]:
		rows = self.db.query('SELECT * FROM stock_missing_products')
		if rows:
			ids = [r['id'] for r in rows]
			marks = ','.join('?' for _ in ids)
			products = {p['id']: p for p in self.db.query(f'SELECT * FROM products WHERE id IN ({marks})', ids)}
			for r in rows:
				if r['id'] in products:
					r['product'] = products[r['id']]
		return rows

	def product_details(self, product_id: int) -> dict:
		self._require_product(product_id)
		db = self.db
		current = db.one('SELECT * FROM stock_current WHERE product_id = ?', [product_id]) or {
			'amount': 0, 'value': 0, 'amount_opened': 0, 'amount_aggregated': 0,
			'amount_opened_aggregated': 0, 'is_aggregated_amount': 0,
		}
		details = db.one('SELECT * FROM uihelper_product_details WHERE id = ?', [product_id]) or {}
		product = db.get('products', product_id)
		default_consume_location = None
		if product.get('default_consume_location_id'):
			default_consume_location = db.get('locations', product['default_consume_location_id'])

		return {
			'product': product,
			'product_barcodes': db.query('SELECT * FROM product_barcodes WHERE product_id = ?', [product_id]),
			'last_purchased': details.get('last_purchased_date'),
			'last_used': details.get('last_used_date'),
			'stock_amount': current['amount'],
			'stock_value': current['value'],
			'stock_amount_opened': current['amount_opened'],
			'stock_amount_aggregated': current['amount_aggregated'],
			'stock_amount_opened_aggregated': current['amount_opened_aggregated'],
			'quantity_unit_stock': db.get('quantity_units', product['qu_id_stock']),
			'default_quantity_unit_purchase': db.get('quantity_units', product['qu_id_purchase']),
			'default_quantity_unit_consume': db.get('quantity_units', product['qu_id_consume']),
			'quantity_unit_price': db.get('quantity_units', product['qu_id_price']),
			'last_price': details.get('last_purchased_price'),
			'avg_price': details.get('average_price'),
			'oldest_price': details.get('current_price'),  # Deprecated
			'current_price': details.get('current_price'),
			'last_shopping_location_id': details.get('last_purchased_shopping_location_id'),
			'default_shopping_location_id': product.get('shopping_location_id'),
			'next_due_date': details.get('next_due_date'),
			'location': db.get('locations', product['location_id']),
			'average_shelf_life_days': details.get('average_shelf_life_days'),
			'spoil_rate_percent': details.get('spoil_rate'),
			'is_aggregated_amount': current['is_aggregated_amount'],
			'has_childs': php_bool(details.get('has_childs')),
			'default_consume_location': default_consume_location,
			'qu_conversion_factor_purchase_to_stock': details.get('qu_factor_purchase_to_stock'),
			'qu_conversion_factor_price_to_stock': details.get('qu_factor_price_to_stock'),
		}

	def product_id_from_barcode(self, barcode: str) -> int:
		gc = labels.parse_grocycode(barcode)
		if gc is not None:
			if gc[0] != 'p':
				raise GrocyError('Invalid Grocycode')
			try:
				return int(gc[1])
			except ValueError:
				raise GrocyError('Invalid Grocycode')
		row = self.db.one('SELECT product_id FROM product_barcodes WHERE barcode = ? COLLATE NOCASE', [barcode])
		gtin = gs1.gtin_of(barcode) if row is None else None
		if gtin is not None:
			# A GS1 QR or Data Matrix code: the product whose barcode is its GTIN, in any of the forms it's stored in
			forms = gs1.barcode_forms(gtin)
			row = self.db.one(f"SELECT product_id FROM product_barcodes WHERE barcode IN ({','.join('?' * len(forms))}) ORDER BY id LIMIT 1", forms)
			barcode = gtin
		if row is None:
			# A store label (deli, meat counter): another package of the same item
			row = variable_measure.find(self.db, barcode)
		if row is None:
			raise GrocyError(f'No product with barcode {barcode} found')
		return row['product_id']

	def price_history(self, product_id: int) -> list[dict]:
		self._require_product(product_id)
		locations = {r['id']: r for r in self.db.query('SELECT * FROM shopping_locations')}
		return [
			{'date': r['purchased_date'], 'price': r['price'], 'shopping_location': locations.get(r['shopping_location_id'])}
			for r in self.db.query('SELECT * FROM products_price_history WHERE product_id = ? ORDER BY purchased_date DESC', [product_id])
		]

	def stock_entries_where(self, product_id: int, location_id=None, exclude_opened=False, allow_subproducts=False) -> tuple[str, list]:
		if allow_subproducts:
			where = '(product_id IN (SELECT sub_product_id FROM products_resolved WHERE parent_product_id = ?) OR product_id = ?)'
			args: list = [product_id, product_id]
		else:
			where = 'product_id = ?'
			args = [product_id]
		where += ' AND open = 0' if exclude_opened else ' AND open IN (0, 1)'
		if location_id is not None:
			where += ' AND location_id = ?'
			args.append(location_id)
		return where, args

	def product_stock_entries(self, product_id: int, location_id=None, exclude_opened=False, allow_subproducts=False) -> list[dict]:
		where, args = self.stock_entries_where(product_id, location_id, exclude_opened, allow_subproducts)
		return self.db.query(f'SELECT * FROM stock_next_use WHERE {where}', args)

	def stock_locations_where(self, product_id: int, allow_subproducts=False) -> tuple[str, list]:
		if allow_subproducts:
			return ('(product_id IN (SELECT sub_product_id FROM products_resolved WHERE parent_product_id = ?) OR product_id = ?)',
				[product_id, product_id])
		return 'product_id = ?', [product_id]

	# ------------------------------------------------------------------ add

	def add_product(self, product_id: int, amount: float, best_before_date, transaction_type: str, purchased_date, price,
			location_id=None, shopping_location_id=None, transaction_id=None, stock_label_type=0,
			add_exact_amount=False, note=None) -> str:
		self._require_product(product_id)
		amount = float(amount)
		if amount <= 0:
			raise GrocyError("Amount can't be <= 0")

		details = self.product_details(product_id)
		product = details['product']

		# Tare weight: the given amount is the new gross total including the container
		if product['enable_tare_weight_handling'] == 1:
			tare = float(product['tare_weight'] or 0)
			stock_amount = float(details['stock_amount'] or 0)
			if add_exact_amount:
				amount = stock_amount + tare + amount
			if amount <= tare + stock_amount:
				raise GrocyError('The amount cannot be lower or equal than the defined tare weight + current stock amount')
			amount = amount - stock_amount - tare

		if best_before_date is None:
			location = None
			if location_id is not None:
				if not self.location_exists(location_id):
					raise GrocyError('Location does not exist')
				location = self.db.get('locations', location_id)

			after_freezing = product.get('default_best_before_days_after_freezing')
			after_freezing = -2 if after_freezing is None else int(after_freezing)
			default_days = int(product.get('default_best_before_days') or 0)
			if self.config['FEATURE_FLAG_STOCK_PRODUCT_FREEZING'] and location is not None and location.get('is_freezer') == 1 and after_freezing >= -1:
				best_before_date = NEVER if after_freezing == -1 else days_from_today(after_freezing)
			elif default_days > 0:
				best_before_date = days_from_today(default_days)
			else:
				# No default due days (0, a new product's value) means it never expires. Grocy books today,
				# which made every new product due at once.
				best_before_date = NEVER

		if transaction_type not in (TRANSACTION_TYPE_PURCHASE, TRANSACTION_TYPE_INVENTORY_CORRECTION, TRANSACTION_TYPE_SELF_PRODUCTION):
			raise GrocyError(f'Transaction type {transaction_type} is not valid (StockService.AddProduct)')

		if transaction_id is None:
			transaction_id = uniqid()

		def book(entry_amount, stock_id):
			self._log(product_id=product_id, amount=entry_amount, best_before_date=best_before_date,
				purchased_date=purchased_date, stock_id=stock_id, transaction_type=transaction_type, price=price,
				location_id=location_id, transaction_id=transaction_id, shopping_location_id=shopping_location_id, note=note)
			row_id = self.db.insert('stock', {
				'product_id': product_id, 'amount': entry_amount, 'best_before_date': best_before_date,
				'purchased_date': purchased_date, 'stock_id': stock_id, 'price': price, 'location_id': location_id,
				'shopping_location_id': shopping_location_id, 'note': note,
			})
			return self.db.get('stock', row_id)

		if int(stock_label_type or 0) == 2:
			# Label per unit => one stock entry per unit
			for _ in range(int(amount)):
				stock_id = uniqid('x')
				entry = book(1, stock_id)
				self._print_stock_label(details, product_id, stock_id, entry, best_before_date)
		else:
			stock_id = uniqid()
			entry = book(amount, stock_id)
			if int(stock_label_type or 0) == 1:
				self._print_stock_label(details, product_id, stock_id, entry, best_before_date)

		compact_stock_entries(self.db, product_id)
		if transaction_type == TRANSACTION_TYPE_PURCHASE:
			self._settle_list_item(product, amount, transaction_id)
		return transaction_id

	# ------------------------------------------------------------------ purchases settle the shopping list

	def _preferred_list_id(self) -> int:
		"""The list a purchase settles first: a paired Capture's or Bulk panel's own list, otherwise the default one."""
		from . import devices
		device = devices.device_for_key(self.db, self.ctx.key)
		if device is not None:
			try:
				return int(device['settings'].get('shopping_list_id') or 1)
			except (TypeError, ValueError):
				pass
		return 1

	def _to_item_unit(self, product: dict, amount: float, item: dict, item_product: dict) -> float:
		"""[amount] of [product] in its stock unit, in the list item's unit. The item counts in its own qu_id, or
		its product's purchase unit without one (as the apps show it). No conversion known: one for one."""
		to_qu = item.get('qu_id') if item.get('qu_id') not in (None, '', -1) else item_product.get('qu_id_purchase')
		from_qu = product['qu_id_stock']
		if to_qu is None or int(to_qu) == int(from_qu):
			return amount
		for pid in (product['id'], item_product['id']):
			conv = self._conversion(pid, from_qu, to_qu)
			if conv is not None:
				return amount * float(conv['factor'])
		return amount

	def _settle_list_item(self, product: dict, amount: float, transaction_id: str):
		"""A purchase settles the product's shopping list item: the same product's first, otherwise its parent's
		(the list holds "Tortilla Chips", the purchase is a kind of them). Of several lists, the preferred one
		(_preferred_list_id), then the lowest. It lowers the item's amount by what was bought, in the item's unit,
		or ticks it (done = 1, amount kept) once that's covered. basil_purchase_list_items (migration 9042)
		remembers what it did, so undoing the purchase puts the item back (sabourinj/Basil#40)."""
		preferred = self._preferred_list_id()
		item = None
		for pid in (product['id'], product.get('parent_product_id')):
			if not pid:
				continue
			item = self.db.one(
				'''SELECT * FROM shopping_list WHERE product_id = ? AND IFNULL(done, 0) = 0
				ORDER BY CASE WHEN shopping_list_id = ? THEN 0 ELSE 1 END, shopping_list_id, id LIMIT 1''', [pid, preferred])
			if item is not None:
				break
		if item is None:
			return
		item_product = product if item['product_id'] == product['id'] else self.db.get('products', item['product_id'])
		bought = self._to_item_unit(product, amount, item, item_product)
		wanted = float(item['amount'] or 0)
		if bought >= wanted - EPSILON:
			self.db.update('shopping_list', item['id'], {'done': 1})
			taken, ticked = 0.0, 1
		else:
			self.db.update('shopping_list', item['id'], {'amount': wanted - bought})
			taken, ticked = bought, 0
		self.db.execute('''INSERT OR REPLACE INTO basil_purchase_list_items (transaction_id, shopping_list_row_id, amount, ticked)
			VALUES (?, ?, ?, ?)''', [transaction_id, item['id'], taken, ticked])

	def _unsettle_list_item(self, transaction_id):
		"""A purchase undone: the list item it settled (_settle_list_item) gets back what it took off, and is
		unticked if the purchase ticked it. Whatever else changed on the item since stays."""
		if not transaction_id:
			return
		row = self.db.one('SELECT * FROM basil_purchase_list_items WHERE transaction_id = ?', [transaction_id])
		if row is None:
			return
		self.db.execute('DELETE FROM basil_purchase_list_items WHERE transaction_id = ?', [transaction_id])
		item = self.db.get('shopping_list', row['shopping_list_row_id'])
		if item is None:
			return
		changes = {}
		if row['amount']:
			changes['amount'] = float(item['amount'] or 0) + float(row['amount'])
		if row['ticked']:
			changes['done'] = 0
		if changes:
			self.db.update('shopping_list', item['id'], changes)

	def _print_stock_label(self, details, product_id, stock_id, entry, due_date):
		if not self.config['FEATURE_FLAG_LABEL_PRINTER'] or not self.config['LABEL_PRINTER_RUN_SERVER']:
			return
		data = labels.label_data(self.config, {
			'product': details['product']['name'],
			'grocycode': labels.grocycode('p', product_id, [stock_id]),
			'details': details,
			'stock_entry': entry,
		})
		if self.config['FEATURE_FLAG_STOCK_BEST_BEFORE_DATE_TRACKING']:
			data['due_date'] = f'DD: {due_date}'
		labels.print_later(self.config, data)

	# ------------------------------------------------------------------ consume

	@staticmethod
	def _just_entry(entries: list[dict], stock_id, amount: float, where: str = '') -> list[dict]:
		"""The one stock entry a label (or a pick) names, out of [entries]. It refuses when that entry is gone
		(used up, removed) or holds less than [amount], rather than booking nothing: the product's other
		stock isn't what was asked for."""
		mine = [e for e in entries if e['stock_id'] == stock_id]
		if not mine:
			raise GrocyError(f"That item isn't in stock{where} any more: it was used up or removed")
		have = sum(float(e['amount']) for e in mine)
		if amount > have + EPSILON:
			raise GrocyError(f'That item only has {have:g} left{where}')
		return mine

	def consume_product(self, product_id: int, amount: float, spoiled: bool, transaction_type: str,
			specific_stock_entry_id='default', recipe_id=None, location_id=None, transaction_id=None,
			allow_subproducts=False, consume_exact_amount=False) -> str:
		self._require_product(product_id)
		amount = float(amount)
		if amount <= 0:
			raise GrocyError("Amount can't be <= 0")
		if location_id is not None and not self.location_exists(location_id):
			raise GrocyError('Location does not exist')

		details = self.product_details(product_id)
		product = details['product']

		if product['enable_tare_weight_handling'] == 1:
			tare = float(product['tare_weight'] or 0)
			stock_amount = float(details['stock_amount'] or 0)
			if consume_exact_amount:
				amount = stock_amount + tare - amount
			if amount < tare:
				raise GrocyError('The amount cannot be lower than the defined tare weight')
			amount = abs(amount - stock_amount - tare)

		if transaction_type not in (TRANSACTION_TYPE_CONSUME, TRANSACTION_TYPE_INVENTORY_CORRECTION):
			raise GrocyError(f'Transaction type {transaction_type} is not valid (StockService.ConsumeProduct)')

		entries = self.product_stock_entries(product_id, location_id, False, allow_subproducts)
		if specific_stock_entry_id != 'default':
			entries = self._just_entry(entries, specific_stock_entry_id, amount)

		if location_id is None:
			total = self.db.scalar('SELECT SUM(amount) FROM stock WHERE product_id = ?', [product_id]) or 0
		else:
			total = self.db.scalar('SELECT SUM(amount) FROM stock WHERE product_id = ? AND location_id = ?', [product_id, location_id]) or 0
		if amount > total + EPSILON:
			raise GrocyError('Amount to be consumed cannot be > current unopened stock amount (if supplied, at the desired location)')

		if transaction_id is None:
			transaction_id = uniqid()

		for entry in entries:
			if abs(amount) < EPSILON:
				break

			conversion = None
			if allow_subproducts and entry['product_id'] != product_id:
				sub_product = self.db.get('products', entry['product_id'])
				conversion = self._conversion(entry['product_id'], product['qu_id_stock'], sub_product['qu_id_stock'])
				if conversion is not None:
					amount = amount * conversion['factor']

			log = dict(product_id=entry['product_id'], best_before_date=entry['best_before_date'],
				purchased_date=entry['purchased_date'], used_date=today(), spoiled=int(php_bool(spoiled)),
				stock_id=entry['stock_id'], transaction_type=transaction_type, price=entry['price'],
				opened_date=entry['opened_date'], recipe_id=recipe_id, transaction_id=transaction_id,
				location_id=entry['location_id'], note=entry['note'], shopping_location_id=entry['shopping_location_id'])

			if amount >= entry['amount'] - EPSILON:
				# Take the whole stock entry
				self._log(amount=entry['amount'] * -1, **log)
				self.db.delete('stock', entry['id'])
				amount -= entry['amount']
				if conversion is not None:
					# Convert the rest back to the parent product for the next round
					amount = amount / conversion['factor']
			else:
				# Split the stock entry
				self._log(amount=amount * -1, **log)
				self.db.update('stock', entry['id'], {'amount': entry['amount'] - amount})
				amount = 0

		self._auto_add_missing()
		return transaction_id

	def planned_leftover_eaten(self, product_id: int, transaction_id: str | None = None) -> int | None:
		"""A leftover scanned out: the first meal it's planned for, today or before and not done yet, is done.
		The apps plan a leftover as a note linked to its product (product_id), so it keeps its name once the
		leftover is all eaten and its product deleted; a leftover put on the plan as a product counts too.
		The consume's transaction_id is kept with the meal (basil_leftover_meals, migration 9041), so undoing it
		un-marks that meal. Returns the meal plan entry marked done, if any."""
		row = self.db.one(
			"""SELECT mp.id FROM meal_plan mp
			JOIN products p ON p.id = mp.product_id
			LEFT JOIN meal_plan_sections s ON s.id = mp.section_id
			WHERE mp.product_id = ? AND p.leftover = 1 AND mp.type IN ('note', 'product')
				AND COALESCE(mp.done, 0) = 0 AND mp.day <= ?
			ORDER BY mp.day, COALESCE(s.sort_number, 0), mp.id
			LIMIT 1""", [product_id, today()])
		if row is None:
			return None
		self.db.update('meal_plan', row['id'], {'done': 1})
		if transaction_id:
			self.db.execute('INSERT OR REPLACE INTO basil_leftover_meals (transaction_id, meal_plan_id) VALUES (?, ?)',
				[transaction_id, row['id']])
		return row['id']

	def _leftover_meal_uneaten(self, transaction_id):
		"""A leftover's consume undone: the meal it marked eaten (planned_leftover_eaten) isn't any more."""
		if not transaction_id:
			return
		row = self.db.one('SELECT meal_plan_id FROM basil_leftover_meals WHERE transaction_id = ?', [transaction_id])
		if row is None:
			return
		self.db.execute('DELETE FROM basil_leftover_meals WHERE transaction_id = ?', [transaction_id])
		if self.db.get('meal_plan', row['meal_plan_id']) is not None:
			self.db.update('meal_plan', row['meal_plan_id'], {'done': 0})

	def _restore_leftover(self, product_id, location_id) -> bool:
		"""A leftover all eaten is deleted by the apps, but its stock log stays (migration 9036). Undoing one of its
		bookings brings it back, with its old id so its log and the meals planned with it find it again, from what
		basil_removed_products kept: its name, unit, group, picture. Where it was kept comes from the booking.
		Returns False when there's nothing to restore it from (not a leftover, or nothing kept)."""
		gone = self.db.one('SELECT * FROM basil_removed_products WHERE id = ? AND leftover = 1', [product_id])
		if gone is None:
			return False
		if self.db.get('locations', location_id) is None:
			location_id = self.db.scalar('SELECT MIN(id) FROM locations')
		qu = gone['qu_id_stock'] if self.db.get('quantity_units', gone['qu_id_stock']) else self.db.scalar('SELECT MIN(id) FROM quantity_units')
		if location_id is None or qu is None:
			return False
		self.db.insert('products', {
			'id': product_id, 'name': gone['name'] or 'Leftover', 'location_id': location_id, 'qu_id_purchase': qu,
			'qu_id_stock': qu, 'qu_id_consume': qu, 'qu_id_price': qu,
			'product_group_id': gone['product_group_id'] if self.db.get('product_groups', gone['product_group_id']) else None,
			'picture_file_name': gone['picture_file_name'], 'leftover': 1,
		})
		self.db.execute('DELETE FROM basil_removed_products WHERE id = ?', [product_id])
		return True

	# ------------------------------------------------------------------ edit

	def edit_stock_entry(self, stock_row_id: int, amount: float, best_before_date, location_id, shopping_location_id,
			price, open_, purchased_date, note=None) -> str:
		row = self.db.get('stock', stock_row_id)
		if row is None:
			raise GrocyError('Stock does not exist')

		correlation_id = uniqid()
		transaction_id = uniqid()
		self._log(product_id=row['product_id'], amount=row['amount'], best_before_date=row['best_before_date'],
			purchased_date=row['purchased_date'], stock_id=row['stock_id'], transaction_type=TRANSACTION_TYPE_STOCK_EDIT_OLD,
			price=row['price'], opened_date=row['opened_date'], location_id=row['location_id'],
			shopping_location_id=row['shopping_location_id'], correlation_id=correlation_id,
			transaction_id=transaction_id, stock_row_id=row['id'], note=row['note'])

		opened_date = row['opened_date']
		if php_bool(open_) and opened_date is None:
			opened_date = today()
		elif not php_bool(open_):
			opened_date = None

		self.db.update('stock', row['id'], {
			'amount': amount, 'price': price, 'best_before_date': best_before_date, 'location_id': location_id,
			'shopping_location_id': shopping_location_id, 'opened_date': opened_date, 'open': int(php_bool(open_)),
			'purchased_date': purchased_date, 'note': note,
		})

		self._log(product_id=row['product_id'], amount=amount, best_before_date=best_before_date,
			purchased_date=purchased_date, stock_id=row['stock_id'], transaction_type=TRANSACTION_TYPE_STOCK_EDIT_NEW,
			price=price, opened_date=opened_date, location_id=location_id, shopping_location_id=shopping_location_id,
			correlation_id=correlation_id, transaction_id=transaction_id, stock_row_id=row['id'], note=note)

		compact_stock_entries(self.db, row['product_id'])
		return transaction_id

	# ------------------------------------------------------------------ inventory

	def inventory_product(self, product_id: int, new_amount: float, best_before_date, location_id=None, price=None,
			shopping_location_id=None, purchased_date=None, stock_label_type=0, note=None):
		self._require_product(product_id)
		new_amount = float(new_amount)
		details = self.product_details(product_id)
		product = details['product']

		if price is None:
			price = details['last_price']
		if shopping_location_id is None:
			shopping_location_id = details['last_shopping_location_id']
		if purchased_date is None:
			purchased_date = today()

		tare_enabled = product['enable_tare_weight_handling'] == 1
		container = float(product['tare_weight'] or 0) if tare_enabled else 0
		stock_amount = float(details['stock_amount'] or 0)

		if abs(new_amount - (stock_amount + container)) < EPSILON:
			raise GrocyError('The new amount cannot equal the current stock amount')
		if new_amount > stock_amount + container:
			booking = new_amount if tare_enabled else new_amount - stock_amount
			return self.add_product(product_id, booking, best_before_date, TRANSACTION_TYPE_INVENTORY_CORRECTION,
				purchased_date, price, location_id, shopping_location_id, None, stock_label_type, False, note)
		booking = new_amount if tare_enabled else stock_amount - new_amount
		return self.consume_product(product_id, booking, False, TRANSACTION_TYPE_INVENTORY_CORRECTION)

	# ------------------------------------------------------------------ open

	def open_product(self, product_id: int, amount: float, location_id=None, specific_stock_entry_id='default',
			transaction_id=None, allow_subproducts=False) -> str:
		self._require_product(product_id)
		amount = float(amount)
		product = self.db.get('products', product_id)
		if product['disable_open'] == 1:
			raise GrocyError("Product can't be opened")

		details = self.product_details(product_id)
		entries = self.product_stock_entries(product_id, location_id, True, allow_subproducts)

		if product['enable_tare_weight_handling'] == 1:
			raise GrocyError('Opening tare weight handling enabled products is not supported')

		if location_id is None:
			unopened = self.db.scalar('SELECT SUM(amount) FROM stock WHERE product_id = ? AND open = 0', [product_id]) or 0
		else:
			unopened = self.db.scalar('SELECT SUM(amount) FROM stock WHERE product_id = ? AND open = 0 AND location_id = ?', [product_id, location_id]) or 0
		if amount > unopened + EPSILON:
			raise GrocyError('Amount to be opened cannot be > current unopened stock amount (if supplied, at the desired location)')

		if specific_stock_entry_id != 'default':
			entries = self._just_entry(entries, specific_stock_entry_id, amount, ' unopened')

		if transaction_id is None:
			transaction_id = uniqid()

		days_after_open = int(product.get('default_best_before_days_after_open') or 0)
		for entry in entries:
			if abs(amount) < EPSILON:
				break

			new_bbd = entry['best_before_date']
			if days_after_open > 0:
				new_bbd = days_from_today(days_after_open)
				# The new due date is never later than the original one
				if entry['best_before_date'] and new_bbd > entry['best_before_date']:
					new_bbd = entry['best_before_date']
				if product.get('auto_reprint_stock_label') == 1 and new_bbd != entry['best_before_date']:
					self._print_stock_label(details, product_id, entry['stock_id'], entry, new_bbd)

			if allow_subproducts and entry['product_id'] != product_id:
				sub_product = self.db.get('products', entry['product_id'])
				conversion = self._conversion(entry['product_id'], product['qu_id_stock'], sub_product['qu_id_stock'])
				if conversion is not None:
					amount = amount * conversion['factor']

			log = dict(product_id=entry['product_id'], best_before_date=entry['best_before_date'],
				purchased_date=entry['purchased_date'], stock_id=entry['stock_id'], location_id=entry['location_id'],
				shopping_location_id=entry['shopping_location_id'], transaction_type=TRANSACTION_TYPE_PRODUCT_OPENED,
				price=entry['price'], opened_date=today(), transaction_id=transaction_id, note=entry['note'])

			if amount >= entry['amount'] - EPSILON:
				# Mark the whole stock entry as opened
				self._log(amount=entry['amount'], **log)
				self.db.update('stock', entry['id'], {'open': 1, 'opened_date': today(), 'best_before_date': new_bbd})
				amount -= entry['amount']
			else:
				# Split: the rest stays unopened under a new stock_id
				rest = entry['amount'] - amount
				self.db.insert('stock', {
					'product_id': entry['product_id'], 'amount': rest, 'best_before_date': entry['best_before_date'],
					'purchased_date': entry['purchased_date'], 'location_id': entry['location_id'],
					'shopping_location_id': entry['shopping_location_id'], 'stock_id': uniqid(), 'price': entry['price'],
					'note': entry['note'],
				})
				self._log(amount=amount, **log)
				self.db.update('stock', entry['id'], {'amount': amount, 'open': 1, 'opened_date': today(), 'best_before_date': new_bbd})
				entry['amount'] = amount
				amount = 0

			if product.get('move_on_open') == 1:
				to_location = product.get('default_consume_location_id')
				if to_location and to_location != entry['location_id']:
					self.transfer_product(entry['product_id'], entry['amount'], entry['location_id'], to_location,
						entry['stock_id'], transaction_id)

		self._auto_add_missing()
		return transaction_id

	# ------------------------------------------------------------------ transfer

	def transfer_product(self, product_id: int, amount: float, location_from: int, location_to: int,
			specific_stock_entry_id='default', transaction_id=None) -> str:
		self._require_product(product_id)
		amount = float(amount)
		if not self.location_exists(location_from):
			raise GrocyError('Source location does not exist')
		if not self.location_exists(location_to):
			raise GrocyError('Destination location does not exist')

		details = self.product_details(product_id)
		product = details['product']
		if product['enable_tare_weight_handling'] == 1:
			raise GrocyError('Transferring tare weight enabled products is not yet possible')

		at_from = self.db.scalar('SELECT SUM(amount) FROM stock WHERE product_id = ? AND location_id = ?', [product_id, location_from]) or 0
		entries = self.product_stock_entries(product_id, location_from)
		if amount > at_from + EPSILON:
			raise GrocyError('Amount to be transferred cannot be > current stock amount at the source location')

		if specific_stock_entry_id != 'default':
			entries = self._just_entry(entries, specific_stock_entry_id, amount, ' at the source location')

		if transaction_id is None:
			transaction_id = uniqid()

		loc_from = self.db.get('locations', location_from)
		loc_to = self.db.get('locations', location_to)
		after_freezing = product.get('default_best_before_days_after_freezing')
		after_freezing = 0 if after_freezing is None else int(after_freezing)
		after_thawing = int(product.get('default_best_before_days_after_thawing') or 0)

		for entry in entries:
			if abs(amount) < EPSILON:
				break

			new_bbd = entry['best_before_date']
			if self.config['FEATURE_FLAG_STOCK_PRODUCT_FREEZING']:
				# Non-freezer -> freezer: freeze
				if loc_from.get('is_freezer') == 0 and loc_to.get('is_freezer') == 1 and (after_freezing > 0 or after_freezing == -1):
					new_bbd = NEVER if after_freezing == -1 else days_from_today(after_freezing)
				# Freezer -> non-freezer: thaw
				if loc_from.get('is_freezer') == 1 and loc_to.get('is_freezer') == 0 and after_thawing > 0:
					new_bbd = days_from_today(after_thawing)
				if product.get('auto_reprint_stock_label') == 1 and entry['best_before_date'] != new_bbd:
					self._print_stock_label(details, product_id, entry['stock_id'], entry, new_bbd)

			correlation_id = uniqid()
			common = dict(product_id=entry['product_id'], purchased_date=entry['purchased_date'], stock_id=entry['stock_id'],
				price=entry['price'], opened_date=entry['opened_date'], shopping_location_id=entry['shopping_location_id'],
				correlation_id=correlation_id, transaction_id=transaction_id, note=entry['note'])

			if amount >= entry['amount'] - EPSILON:
				# Move the whole stock entry
				self._log(amount=entry['amount'] * -1, best_before_date=entry['best_before_date'],
					transaction_type=TRANSACTION_TYPE_TRANSFER_FROM, location_id=entry['location_id'], **common)
				self._log(amount=entry['amount'], best_before_date=new_bbd, transaction_type=TRANSACTION_TYPE_TRANSFER_TO,
					location_id=location_to, **common)
				self.db.update('stock', entry['id'], {'location_id': location_to, 'best_before_date': new_bbd})
				amount -= entry['amount']
			else:
				# Split: the rest stays, the transferred amount becomes a new entry with the same stock_id
				self._log(amount=amount * -1, best_before_date=entry['best_before_date'],
					transaction_type=TRANSACTION_TYPE_TRANSFER_FROM, location_id=entry['location_id'], **common)
				self._log(amount=amount, best_before_date=new_bbd, transaction_type=TRANSACTION_TYPE_TRANSFER_TO,
					location_id=location_to, **common)
				self.db.update('stock', entry['id'], {'amount': entry['amount'] - amount})
				self.db.insert('stock', {
					'product_id': entry['product_id'], 'amount': amount, 'best_before_date': new_bbd,
					'purchased_date': entry['purchased_date'], 'stock_id': entry['stock_id'], 'price': entry['price'],
					'location_id': location_to, 'shopping_location_id': entry['shopping_location_id'],
					'open': entry['open'], 'opened_date': entry['opened_date'], 'note': entry['note'],
				})
				amount = 0

		return transaction_id

	# ------------------------------------------------------------------ undo

	def _mark_undone(self, log_id):
		self.db.update('stock_log', log_id, {'undone': 1, 'undone_timestamp': now()})

	def undo_booking(self, booking_id, skip_correlated=False):
		db = self.db
		log = db.one('SELECT * FROM stock_log WHERE id = ? AND undone = 0', [booking_id])
		if log is None:
			raise GrocyError('Booking does not exist or was already undone')
		# A leftover's log outlives it (migration 9036): undoing it brings the leftover back. Any other product's log
		# goes with it, so a booking without its product is one that can't be put back.
		if db.get('products', log['product_id']) is None and not self._restore_leftover(log['product_id'], log['location_id']):
			raise GrocyError("This can't be undone: the product was deleted")

		# Undo all correlated bookings first, newest first
		if not skip_correlated and log.get('correlation_id'):
			for b in db.query('SELECT id FROM stock_log WHERE undone = 0 AND correlation_id = ? ORDER BY id DESC', [log['correlation_id']]):
				self.undo_booking(b['id'], True)
			return

		subsequent = db.scalar(
			'SELECT COUNT(*) FROM stock_log WHERE stock_id = :stock_id AND id != :id AND (correlation_id IS NOT NULL OR correlation_id != :corr) AND id > :id AND undone = 0',
			{'stock_id': log['stock_id'], 'id': log['id'], 'corr': log['correlation_id']})
		if subsequent:
			raise GrocyError('Booking has subsequent dependent bookings, undo not possible')

		ttype, amount = log['transaction_type'], log['amount'] or 0

		if ttype == TRANSACTION_TYPE_PURCHASE or (ttype == TRANSACTION_TYPE_INVENTORY_CORRECTION and amount > 0):
			# grocy deletes every stock row with this stock_id here. But purchases of the same
			# product on the same day get compacted into one stock entry (see
			# compact_stock_entries), so that would also remove the earlier purchases. Take
			# back only this booking's amount instead.
			to_remove = float(amount)
			rows = db.query('SELECT * FROM stock WHERE stock_id = ? ORDER BY CASE WHEN location_id = ? THEN 0 ELSE 1 END, id DESC',
				[log['stock_id'], log['location_id']])
			for row in rows:
				if to_remove < EPSILON:
					break
				if row['amount'] <= to_remove + EPSILON:
					db.delete('stock', row['id'])
					to_remove -= row['amount']
				else:
					db.update('stock', row['id'], {'amount': row['amount'] - to_remove})
					to_remove = 0
			self._mark_undone(log['id'])
			if ttype == TRANSACTION_TYPE_PURCHASE:
				self._unsettle_list_item(log['transaction_id'])
		elif ttype == TRANSACTION_TYPE_CONSUME or (ttype == TRANSACTION_TYPE_INVENTORY_CORRECTION and amount < 0):
			db.insert('stock', {
				'product_id': log['product_id'], 'amount': amount * -1, 'best_before_date': log['best_before_date'],
				'purchased_date': log['purchased_date'], 'stock_id': log['stock_id'], 'price': log['price'],
				'opened_date': log['opened_date'], 'open': int(log['opened_date'] is not None),
				'location_id': log['location_id'], 'note': log['note'], 'shopping_location_id': log['shopping_location_id'],
			})
			self._mark_undone(log['id'])
			self._leftover_meal_uneaten(log['transaction_id'])
		elif ttype == TRANSACTION_TYPE_TRANSFER_TO:
			row = db.one('SELECT * FROM stock WHERE stock_id = ? AND location_id = ?', [log['stock_id'], log['location_id']])
			if row is None:
				raise GrocyError('Booking does not exist or was already undone')
			new_amount = row['amount'] - amount
			if abs(new_amount) < EPSILON:
				db.delete('stock', row['id'])
			else:
				db.update('stock', row['id'], {'amount': new_amount})
			self._mark_undone(log['id'])
		elif ttype == TRANSACTION_TYPE_TRANSFER_FROM:
			row = db.one('SELECT * FROM stock WHERE stock_id = ? AND location_id = ?', [log['stock_id'], log['location_id']])
			if row is None:
				db.insert('stock', {
					'product_id': log['product_id'], 'amount': amount * -1, 'best_before_date': log['best_before_date'],
					'purchased_date': log['purchased_date'], 'stock_id': log['stock_id'], 'price': log['price'],
					'opened_date': log['opened_date'], 'open': int(log['opened_date'] is not None),
					'location_id': log['location_id'], 'note': log['note'], 'shopping_location_id': log['shopping_location_id'],
				})
			else:
				db.update('stock', row['id'], {'amount': row['amount'] - amount})
			self._mark_undone(log['id'])
		elif ttype == TRANSACTION_TYPE_PRODUCT_OPENED:
			row = db.one('SELECT id FROM stock WHERE stock_id = ? AND amount = ? AND purchased_date = ? LIMIT 1',
				[log['stock_id'], amount, log['purchased_date']])
			if row is not None:
				db.update('stock', row['id'], {'open': 0, 'opened_date': None, 'best_before_date': log['best_before_date']})
			self._mark_undone(log['id'])
		elif ttype == TRANSACTION_TYPE_STOCK_EDIT_NEW:
			self._mark_undone(log['id'])
		elif ttype == TRANSACTION_TYPE_STOCK_EDIT_OLD:
			row = db.get('stock', log['stock_row_id'])
			if row is None:
				raise GrocyError('Booking does not exist or was already undone')
			db.update('stock', row['id'], {
				'amount': amount, 'best_before_date': log['best_before_date'], 'purchased_date': log['purchased_date'],
				'price': log['price'], 'location_id': log['location_id'], 'open': int(log['opened_date'] is not None),
				'opened_date': log['opened_date'], 'note': log['note'],
			})
			self._mark_undone(log['id'])
		else:
			raise GrocyError('This booking cannot be undone')

	def undo_transaction(self, transaction_id: str):
		bookings = self.db.query('SELECT id FROM stock_log WHERE undone = 0 AND transaction_id = ? ORDER BY id DESC', [transaction_id])
		if not bookings:
			raise GrocyError('This transaction was not found or already undone')
		for b in bookings:
			self.undo_booking(b['id'], True)

	# ------------------------------------------------------------------ products

	def merge_products(self, keep_id: int, remove_id: int):
		if not self.product_exists(keep_id):
			raise GrocyError('$productIdToKeep does not exist or is inactive')
		if not self.product_exists(remove_id):
			raise GrocyError('$productIdToRemove does not exist or is inactive')
		if keep_id == remove_id:
			raise GrocyError('$productIdToKeep cannot equal $productIdToRemove')

		db = self.db
		with db.transaction():
			keep = db.get('products', keep_id)
			remove = db.get('products', remove_id)
			conversion = self._conversion(remove['id'], remove['qu_id_stock'], keep['qu_id_stock'])
			factor = conversion['factor'] if conversion else 1.0
			p = {'keep': keep_id, 'remove': remove_id, 'factor': factor}
			db.execute('UPDATE stock SET product_id = :keep, amount = amount * :factor WHERE product_id = :remove', p)
			db.execute('UPDATE stock_log SET product_id = :keep, amount = amount * :factor WHERE product_id = :remove', p)
			db.execute('UPDATE product_barcodes SET product_id = :keep WHERE product_id = :remove', p)
			db.execute('UPDATE quantity_unit_conversions SET product_id = :keep WHERE product_id = :remove', p)
			db.execute('UPDATE recipes_pos SET product_id = :keep, amount = amount * :factor WHERE product_id = :remove', p)
			db.execute('UPDATE recipes SET product_id = :keep WHERE product_id = :remove', p)
			db.execute('UPDATE meal_plan SET product_id = :keep, product_amount = product_amount * :factor WHERE product_id = :remove', p)
			db.execute('UPDATE shopping_list SET product_id = :keep, amount = amount * :factor WHERE product_id = :remove', p)
			db.execute('DELETE FROM products WHERE id = :remove', p)

	def copy_product(self, product_id: int) -> int:
		if not self.product_exists(product_id):
			raise GrocyError('Product does not exist')
		db = self.db
		name = 'Copy of ' + db.get('products', product_id)['name']
		cols = ('description, product_group_id, active, location_id, shopping_location_id, qu_id_purchase, qu_id_stock, min_stock_amount, '
			'default_best_before_days, default_best_before_days_after_open, default_best_before_days_after_freezing, '
			'default_best_before_days_after_thawing, picture_file_name, enable_tare_weight_handling, tare_weight, not_check_stock_fulfillment_for_recipes, '
			'parent_product_id, calories, cumulate_min_stock_amount_of_sub_products, due_type, quick_consume_amount, hide_on_stock_overview, default_stock_label_type, '
			'should_not_be_frozen, treat_opened_as_out_of_stock, no_own_stock, default_consume_location_id, move_on_open, row_created_timestamp, qu_id_consume, '
			'auto_reprint_stock_label, quick_open_amount, qu_id_price, disable_open, default_purchase_price_type')
		cur = db.execute(f'INSERT INTO products (name, {cols}) SELECT ?, {cols} FROM products WHERE id = ?', [name, product_id])
		new_id = cur.lastrowid
		product_review.record(self.ctx, new_id)

		# Drop conversions the products triggers may have created, then copy the product's own
		db.execute('DELETE FROM quantity_unit_conversions WHERE product_id = ?', [new_id])
		db.execute('''INSERT INTO quantity_unit_conversions (product_id, from_qu_id, to_qu_id, factor)
			SELECT :new, from_qu_id, to_qu_id, factor FROM quantity_unit_conversions q
			WHERE q.product_id = :old AND q.id = (
				SELECT MIN(q2.id) FROM quantity_unit_conversions q2
				WHERE q2.product_id = q.product_id
					AND MIN(q2.from_qu_id, q2.to_qu_id) = MIN(q.from_qu_id, q.to_qu_id)
					AND MAX(q2.from_qu_id, q2.to_qu_id) = MAX(q.from_qu_id, q.to_qu_id))''', {'new': new_id, 'old': product_id})
		db.execute('''INSERT INTO userfield_values (field_id, object_id, value)
			SELECT id, :new, value FROM userfield_values_resolved WHERE entity = 'products' AND object_id = :old''',
			{'new': new_id, 'old': product_id})
		return new_id

	# ------------------------------------------------------------------ shopping list

	@staticmethod
	def _do_not_buy(product: dict | None) -> bool:
		"""A product marked Do Not Buy (migration 9003): adding many to the list at once leaves it off, as the apps do.
		Adding it on its own (add_product_to_shopping_list) still works: the apps warn first."""
		return bool(product) and int(product.get('do_not_buy') or 0) == 1

	def add_missing_products_to_shopping_list(self, list_id=1):
		self._require_list(list_id)
		for missing in self.missing_products():
			product = self.db.get('products', missing['id'])
			if self._do_not_buy(product):
				continue
			to_add = round(float(missing['amount_missing'] or 0), 2)
			existing = self.db.one('SELECT * FROM shopping_list WHERE product_id = ?', [missing['id']])
			if existing:
				if (existing['amount'] or 0) < to_add:
					self.db.update('shopping_list', existing['id'], {'amount': to_add, 'shopping_list_id': list_id})
			else:
				self.db.insert('shopping_list', {'product_id': missing['id'], 'amount': to_add, 'shopping_list_id': list_id,
					'qu_id': product['qu_id_purchase']})

	def _add_due_to_shopping_list(self, rows, list_id):
		for row in rows:
			if self.db.one('SELECT 1 FROM shopping_list WHERE product_id = ?', [row['product_id']]):
				continue
			product = self.db.get('products', row['product_id'])
			if self._do_not_buy(product):
				continue
			self.db.insert('shopping_list', {'product_id': row['product_id'], 'amount': 1, 'shopping_list_id': list_id,
				'qu_id': product['qu_id_purchase']})

	def add_overdue_products_to_shopping_list(self, list_id=1):
		self._require_list(list_id)
		self._add_due_to_shopping_list(self.due_products(-1), list_id)

	def add_expired_products_to_shopping_list(self, list_id=1):
		self._require_list(list_id)
		self._add_due_to_shopping_list(self.due_products(1, False, 2), list_id)

	def add_product_to_shopping_list(self, product_id, amount=1, qu_id=-1, note=None, list_id=1):
		self._require_list(list_id)
		self._require_product(product_id)
		if qu_id == -1 or qu_id == '-1':
			qu_id = self.db.get('products', product_id)['qu_id_purchase']
		existing = self.db.one('SELECT * FROM shopping_list WHERE product_id = ? AND shopping_list_id = ?', [product_id, list_id])
		if existing:
			self.db.update('shopping_list', existing['id'], {'amount': (existing['amount'] or 0) + float(amount),
				'shopping_list_id': list_id, 'note': note})
		else:
			self.db.insert('shopping_list', {'product_id': product_id, 'amount': amount, 'qu_id': qu_id,
				'shopping_list_id': list_id, 'note': note})

	def remove_product_from_shopping_list(self, product_id, amount=1, list_id=1):
		self._require_list(list_id)
		row = self.db.one('SELECT * FROM shopping_list WHERE product_id = ?', [product_id])
		if row is None:
			return
		decimals = int(float(self.ctx.users.get_setting('stock_decimal_places_amounts') or 0))
		zeros = max(decimals - (0 if decimals <= 0 else 1), 0)
		threshold = float('0.' + '0' * zeros + '1')
		new_amount = (row['amount'] or 0) - float(amount)
		if new_amount < threshold:
			self.db.delete('shopping_list', row['id'])
		else:
			self.db.update('shopping_list', row['id'], {'amount': new_amount})

	def clear_shopping_list(self, list_id=1, done_only=False):
		self._require_list(list_id)
		if done_only:
			self.db.execute('DELETE FROM shopping_list WHERE shopping_list_id = ? AND IFNULL(done, 0) = 1', [list_id])
		else:
			self.db.execute('DELETE FROM shopping_list WHERE shopping_list_id = ?', [list_id])

	def copy_shopping_list(self, list_id) -> int:
		self._require_list(list_id)
		name = 'Copy of ' + self.db.get('shopping_lists', list_id)['name']
		cur = self.db.execute('INSERT INTO shopping_lists (name, description) SELECT ?, description FROM shopping_lists WHERE id = ?', [name, list_id])
		new_id = cur.lastrowid
		self.db.note_origin('shopping_lists', new_id)
		self.db.execute('''INSERT INTO shopping_list (shopping_list_id, product_id, note, amount, done, qu_id)
			SELECT ?, product_id, note, amount, done, qu_id FROM shopping_list WHERE shopping_list_id = ?''', [new_id, list_id])
		return new_id
