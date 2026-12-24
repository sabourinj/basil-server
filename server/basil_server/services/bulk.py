"""What a Basil Bulk panel shows: the active products with the Bulk box ticked (products.bulk, migration 9009),
each with its stock amount and stock unit. One small answer in place of paging through every product and then
asking about each bulk one in turn, which a panel with a few dozen KB to spare had to do against grocy."""

from __future__ import annotations

from ..db import Database


def items(db: Database) -> list[dict]:
	"""The bulk products by name. amount is stock_amount as /stock/products/{id} gives it: the product's own
	stock, 0 for one that has none. unit and unit_plural are the stock unit's names, null for a unit that's gone."""
	rows = db.query(
		'SELECT p.id, p.name, IFNULL(sc.amount, 0) AS amount, p.min_stock_amount, '
		'qu.name AS unit, qu.name_plural AS unit_plural '
		'FROM products p '
		'LEFT JOIN stock_current sc ON sc.product_id = p.id '
		'LEFT JOIN quantity_units qu ON qu.id = p.qu_id_stock '
		'WHERE p.bulk = 1 AND p.active = 1 '
		'ORDER BY p.name COLLATE NOCASE, p.id')
	return [{
		'id': r['id'],
		'name': r['name'],
		'amount': r['amount'] or 0,
		'min_stock_amount': r['min_stock_amount'] or 0,
		'unit': r['unit'],
		'unit_plural': r['unit_plural'] or r['unit'],
	} for r in rows]
