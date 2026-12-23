"""Recipe amounts that look like the wrong unit, for the apps to ask about (migration 9031).

An ingredient row's amount is in its product's stock unit. When that unit is a Pack, a Bag or a Loaf, an
amount meant as a count ("2 eggs", "6 nuggets", "2 slices") reads as 2 packs, 6 bags or 2 loaves, and the
recipe's servings multiply it from there: 8 packs of eggs for 4. Recipes made from meal ideas did this
before 0.8.20, and a person can do it too. Two kinds are asked about, each with a fix:

  "piece"  stored as a whole number of the stock unit, when the product has a unit for one piece (Piece,
           Egg, or its consume unit when that's smaller, such as a Slice of a Loaf: recipe_steps.count_unit).
           The fix keeps the number and makes it that unit: 2 Packs -> 2 Pieces.
  "bulk"   stored as 2 or more of a stock unit that is neither a piece nor a measure, when the product has no
           unit for one piece. The fix makes the row only check that some is in stock, showing the number as
           written ("6"), so servings can't multiply it and cooking doesn't use up every bag.

"Keep" marks the row's amount right as it is (recipes_pos.amount_checked), and it isn't asked about again.
"""

from __future__ import annotations

from ..errors import GrocyError
from .recipe_steps import count_unit, is_measure, piece_like


def _rows(db, recipe_id=None, pos_id=None) -> list[dict]:
	sql = '''SELECT rp.id, rp.recipe_id, rp.product_id, rp.amount, rp.qu_id, p.name AS product_name, p.qu_id_stock, p.qu_id_consume
		FROM recipes_pos rp
		JOIN products p ON p.id = rp.product_id
		JOIN recipes r ON r.id = rp.recipe_id
		WHERE IFNULL(rp.only_check_single_unit_in_stock, 0) = 0 AND IFNULL(rp.amount_checked, 0) = 0
			AND rp.qu_id = p.qu_id_stock AND r.type = 'normal\''''
	args = []
	if recipe_id is not None:
		sql += ' AND rp.recipe_id = ?'
		args.append(recipe_id)
	if pos_id is not None:
		sql += ' AND rp.id = ?'
		args.append(pos_id)
	return db.query(sql + ' ORDER BY rp.recipe_id, rp.id', args)


def checks(db, recipe_id=None, pos_id=None) -> list[dict]:
	"""The ingredient rows to ask about, a recipe's or every normal recipe's. -> [{"recipe_pos_id",
	"recipe_id", "product_id", "kind", "amount", "qu_id", "fix_qu_id", "fix_amount"}]: amount is the number
	as stored, in qu_id (the stock unit). For "piece", the fix stores fix_amount of the stock unit and shows
	it in fix_qu_id, as the same number; for "bulk", fix_qu_id and fix_amount are null."""
	rows = _rows(db, recipe_id, pos_id)
	if not rows:
		return []
	units = {u['id']: u for u in db.query('SELECT id, name, name_plural FROM quantity_units')}
	ids = sorted({r['product_id'] for r in rows})
	conversions = db.query(f'''SELECT product_id, from_qu_id, to_qu_id, factor FROM cache__quantity_unit_conversions_resolved
		WHERE product_id IN ({','.join('?' * len(ids))})''', ids)
	out = []
	for r in rows:
		amount = float(r['amount'] or 0)
		if amount < 1 or abs(amount - round(amount)) > 1e-6:
			continue  # a part of a pack (0.25) is a measure someone chose
		stock_unit = units.get(r['qu_id_stock'])
		product = {'id': r['product_id'], 'name': r['product_name'], 'qu_id_stock': r['qu_id_stock'], 'qu_id_consume': r['qu_id_consume']}
		if stock_unit is None or is_measure(stock_unit) or piece_like(stock_unit, [r['product_name']]):
			continue
		check = {'recipe_pos_id': r['id'], 'recipe_id': r['recipe_id'], 'product_id': r['product_id'], 'amount': round(amount),
			'qu_id': r['qu_id_stock'], 'fix_qu_id': None, 'fix_amount': None}
		unit = count_unit(product, units, conversions)
		if unit is not None and unit[0] != r['qu_id_stock']:
			check.update({'kind': 'piece', 'fix_qu_id': unit[0], 'fix_amount': amount / unit[1]})
		elif amount >= 2:
			check['kind'] = 'bulk'
		else:
			continue
		out.append(check)
	return out


def settle(db, pos_id: int, action: str) -> int:
	"""Fixes one row as its check says, or keeps it as it is. -> its recipe's id"""
	pos = db.get('recipes_pos', pos_id)
	if pos is None:
		raise GrocyError('That ingredient does not exist')
	if action == 'keep':
		db.update('recipes_pos', pos_id, {'amount_checked': 1})
		return pos['recipe_id']
	if action != 'fix':
		raise GrocyError('action is "fix" or "keep"')
	found = checks(db, pos_id=pos_id)
	if not found:
		raise GrocyError("That ingredient's amount has nothing to fix")
	c = found[0]
	if c['kind'] == 'piece':
		db.update('recipes_pos', pos_id, {'amount': c['fix_amount'], 'qu_id': c['fix_qu_id']})
	else:
		db.update('recipes_pos', pos_id, {'amount': 1, 'only_check_single_unit_in_stock': 1, 'variable_amount': '%g' % c['amount']})
	return pos['recipe_id']
