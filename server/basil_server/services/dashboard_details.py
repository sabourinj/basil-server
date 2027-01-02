"""What the dashboard doesn't show, for Gemini's insights (services/dashboard_insights.py) to dig into: product by
product detail behind the stock section's tiles, read from stock_log and the stock on hand.

* products: the most spent on in the period, each with what it cost per unit then and usually (the year before
  the period), the stores it came from, and how much was used and thrown out.
* price_changes: products whose price in the period moved 10% or more from their usual price, with the store
  that was cheapest for them over the year.
* stores: spending by store, in the period and the one before.
* thrown_out: products thrown out, how often, what it cost, and how many days past their due date on average.
* biggest_purchases: the period's largest single purchases.
* buying_rhythm: what was bought on three or more days in the last 90: days between purchases, days since the
  last, and how much is on hand now. A generic product's brands count as the generic product (Milk, not each
  brand of milk), so switching brands isn't read as having stopped buying it.
* on_hand: stock due in the next 7 days, past due, below its minimum, and sitting unused for 60 days or more.
  Below its minimum is the shopping list's missing products (the stock_missing_products view), so a generic
  product counts the stock of its brands, as Shop's missing products do.

Numbers are rounded; lists are short, so the request stays small.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict

from ..db import Database

NEVER = '2999-12-31'
PRICE_MOVE = 10.0  # percent
UNUSED_DAYS = 60
SOON_DAYS = 7
RHYTHM_DAYS = 90

NAME = 'COALESCE(p.name, d.name)'
JOINS = '''LEFT JOIN products p ON p.id = l.product_id
	LEFT JOIN basil_removed_products d ON d.id = l.product_id AND p.id IS NULL
	LEFT JOIN product_groups g ON g.id = COALESCE(p.product_group_id, d.product_group_id)
	LEFT JOIN quantity_units u ON u.id = COALESCE(p.qu_id_stock, d.qu_id_stock)
	LEFT JOIN shopping_locations s ON s.id = l.shopping_location_id'''


def _r(v, places=2):
	v = round(float(v or 0), places)
	return int(v) if float(v).is_integer() else v


def _days(a: str, b: str) -> int:
	return (dt.date.fromisoformat(b[:10]) - dt.date.fromisoformat(a[:10])).days


def _bought(db: Database, start: str, end: str) -> list[dict]:
	return db.query(f'''SELECT l.product_id, l.amount, l.price, {NAME} AS product, g.name AS grp, u.name AS unit,
			s.name AS store, COALESCE(l.purchased_date, date(l.row_created_timestamp)) AS day
		FROM stock_log l {JOINS}
		WHERE l.transaction_type = 'purchase' AND l.undone = 0
			AND COALESCE(l.purchased_date, date(l.row_created_timestamp)) BETWEEN ? AND ?''', [start, end])


def _finished(db: Database, start: str, end: str) -> list[dict]:
	return db.query(f'''SELECT l.product_id, l.stock_id, l.amount, l.price, l.spoiled, l.best_before_date, {NAME} AS product,
			COALESCE(l.used_date, date(l.row_created_timestamp)) AS day
		FROM stock_log l {JOINS}
		WHERE l.transaction_type = 'consume' AND l.undone = 0
			AND COALESCE(l.used_date, date(l.row_created_timestamp)) BETWEEN ? AND ?''', [start, end])


def _unit_price(rows) -> float | None:
	amount = sum(float(r['amount'] or 0) for r in rows if r['price'])
	cost = sum(float(r['amount'] or 0) * float(r['price'] or 0) for r in rows if r['price'])
	return cost / amount if amount > 0 else None


def _change(now, usual):
	return None if not now or not usual else _r(100.0 * (now - usual) / usual, 1)


def stock_details(db: Database, board: dict) -> dict:
	start, end = board['from'], board['to']
	end_day = dt.date.fromisoformat(end)
	year_start = (dt.date.fromisoformat(start) - dt.timedelta(days=365)).isoformat()
	before_start = (dt.date.fromisoformat(start) - dt.timedelta(days=1)).isoformat()

	now = _bought(db, start, end)
	history = _bought(db, year_start, before_start)
	finished = _finished(db, start, end)

	by_product: dict = defaultdict(list)
	for r in now:
		by_product[r['product_id']].append(r)
	usual_rows: dict = defaultdict(list)
	for r in history:
		usual_rows[r['product_id']].append(r)
	year_rows: dict = defaultdict(list)
	for r in history + now:
		year_rows[r['product_id']].append(r)

	used, thrown, thrown_value, late_days = defaultdict(set), defaultdict(set), defaultdict(float), defaultdict(list)
	names = {}
	for r in finished:
		names[r['product_id']] = r['product'] or 'A product'
		key = r['stock_id'] or id(r)
		if int(r['spoiled'] or 0):
			thrown[r['product_id']].add(key)
			thrown_value[r['product_id']] += -float(r['amount'] or 0) * float(r['price'] or 0)
			due = str(r['best_before_date'] or '')[:10]
			if due and due < NEVER:
				late_days[r['product_id']].append(_days(due, r['day']))
		else:
			used[r['product_id']].add(key)

	def cheapest_store(pid):
		stores: dict = defaultdict(list)
		for r in year_rows[pid]:
			if r['store'] and r['price']:
				stores[r['store']].append(r)
		priced = [(s, _unit_price(rows)) for s, rows in stores.items()]
		priced = [(s, p) for s, p in priced if p]
		if len(priced) < 2:
			return None
		s, p = min(priced, key=lambda sp: sp[1])
		return {'store': s, 'price_per_unit': _r(p)}

	products = []
	for pid, rows in by_product.items():
		spent = sum(float(r['amount'] or 0) * float(r['price'] or 0) for r in rows)
		price, usual = _unit_price(rows), _unit_price(usual_rows[pid])
		products.append({
			'product': rows[0]['product'] or 'A product', 'group': rows[0]['grp'], 'unit': rows[0]['unit'],
			'spent': _r(spent), 'times_bought': len(rows), 'amount_bought': _r(sum(float(r['amount'] or 0) for r in rows)),
			'price_per_unit': _r(price) if price else None, 'usual_price_per_unit': _r(usual) if usual else None,
			'price_change_pct': _change(price, usual),
			'stores': sorted({r['store'] for r in rows if r['store']}),
			'used': len(used.get(pid, ())), 'thrown_out': len(thrown.get(pid, ())),
			'_pid': pid, '_spent': spent,
		})
	products.sort(key=lambda p: -p['_spent'])

	price_changes = []
	for p in products:
		if p['price_change_pct'] is not None and abs(p['price_change_pct']) >= PRICE_MOVE:
			price_changes.append({'product': p['product'], 'unit': p['unit'], 'price_per_unit': p['price_per_unit'],
				'usual_price_per_unit': p['usual_price_per_unit'], 'change_pct': p['price_change_pct'],
				'bought_at': p['stores'], 'cheapest_this_year': cheapest_store(p['_pid'])})
	price_changes.sort(key=lambda c: -abs(c['change_pct']))

	def store_totals(rows):
		out: dict = defaultdict(lambda: [0.0, 0])
		for r in rows:
			out[r['store'] or 'No store'][0] += float(r['amount'] or 0) * float(r['price'] or 0)
			out[r['store'] or 'No store'][1] += 1
		return out
	was = store_totals(_bought(db, board['previous_from'], board['previous_to']))
	stores = [{'store': s, 'spent': _r(v[0]), 'purchases': v[1], 'spent_before': _r(was[s][0]) if s in was else 0}
		for s, v in sorted(store_totals(now).items(), key=lambda kv: -kv[1][0])][:8]

	thrown_out = sorted(({'product': names[pid], 'times': len(keys), 'value': _r(thrown_value[pid]),
		'avg_days_past_due': _r(sum(late_days[pid]) / len(late_days[pid]), 0) if late_days[pid] else None,
		'bought_in_period': sum(1 for r in by_product.get(pid, []))}
		for pid, keys in thrown.items() if keys), key=lambda t: (-t['times'], -t['value']))[:8]

	biggest = sorted(now, key=lambda r: -float(r['amount'] or 0) * float(r['price'] or 0))[:5]
	biggest_purchases = [{'product': r['product'] or 'A product', 'day': r['day'], 'store': r['store'],
		'amount': _r(r['amount']), 'unit': r['unit'], 'cost': _r(float(r['amount'] or 0) * float(r['price'] or 0))}
		for r in biggest if float(r['amount'] or 0) * float(r['price'] or 0) > 0]

	# By generic product: a brand's purchases count as its generic product's
	rhythm_from = (end_day - dt.timedelta(days=RHYTHM_DAYS - 1)).isoformat()
	generic = {r['id']: r for r in db.query('SELECT id, name, parent_product_id FROM products')}
	def top(pid):
		parent = (generic.get(pid) or {}).get('parent_product_id')
		return parent if parent in generic else pid
	have: dict = defaultdict(float)
	for r in db.query('SELECT product_id, SUM(amount) AS amount FROM stock GROUP BY product_id'):
		have[top(r['product_id'])] += float(r['amount'] or 0)
	days_by: dict = defaultdict(set)
	rhythm_names, brands = {}, defaultdict(set)
	for r in _bought(db, rhythm_from, end):
		key = top(r['product_id'])
		days_by[key].add(r['day'][:10])
		rhythm_names[key] = (generic.get(key) or {}).get('name') or r['product'] or 'A product'
		if key != r['product_id'] and r['product']:
			brands[key].add(r['product'])
	buying_rhythm = []
	for pid, ds in days_by.items():
		ds = sorted(ds)
		if len(ds) < 3:
			continue
		gaps = [_days(a, b) for a, b in zip(ds, ds[1:])]
		row = {'product': rhythm_names[pid], 'times': len(ds), 'every_days': _r(sum(gaps) / len(gaps), 1),
			'days_since_last': _days(ds[-1], end), 'on_hand': _r(have[pid])}
		if brands[pid]:
			row['brands_bought'] = sorted(brands[pid])
		buying_rhythm.append(row)
	buying_rhythm.sort(key=lambda b: -b['times'])

	return {
		'products': [{k: v for k, v in p.items() if not k.startswith('_')} for p in products[:15]],
		'price_changes': price_changes[:8],
		'stores': stores,
		'thrown_out': thrown_out,
		'biggest_purchases': biggest_purchases,
		'buying_rhythm': buying_rhythm[:8],
		'on_hand': on_hand(db, end_day),
	}


def on_hand(db: Database, today: dt.date) -> dict:
	t = today.isoformat()
	soon = (today + dt.timedelta(days=SOON_DAYS)).isoformat()
	rows = db.query('''SELECT st.product_id, p.name AS product, u.name AS unit, st.amount, st.price, date(st.best_before_date) AS due,
			COALESCE(st.purchased_date, date(st.row_created_timestamp)) AS bought
		FROM stock st JOIN products p ON p.id = st.product_id LEFT JOIN quantity_units u ON u.id = p.qu_id_stock
		WHERE st.amount > 0''')

	def item(r, **more):
		return {'product': r['product'], 'amount': _r(r['amount']), 'unit': r['unit'],
			'value': _r(float(r['amount'] or 0) * float(r['price'] or 0)), **more}
	dated = [r for r in rows if r['due'] and r['due'] < NEVER]
	due_soon = sorted((item(r, days_left=_days(t, r['due'])) for r in dated if t <= r['due'] <= soon), key=lambda i: i['days_left'])
	past_due = sorted((item(r, days_past=_days(r['due'], t)) for r in dated if r['due'] < t), key=lambda i: -i['value'])

	last_used = {r['product_id']: r['day'] for r in db.query('''SELECT product_id, MAX(COALESCE(used_date, date(row_created_timestamp))) AS day
		FROM stock_log WHERE transaction_type = 'consume' AND undone = 0 GROUP BY product_id''')}
	cutoff = (today - dt.timedelta(days=UNUSED_DAYS)).isoformat()
	unused: dict = {}
	for r in rows:
		if r['bought'] and r['bought'][:10] <= cutoff and (last_used.get(r['product_id']) or '') <= cutoff:
			u = unused.setdefault(r['product_id'], {'product': r['product'], 'amount': 0.0, 'unit': r['unit'], 'value': 0.0,
				'last_used': last_used.get(r['product_id']), 'bought': r['bought'][:10]})
			u['amount'] += float(r['amount'] or 0)
			u['value'] += float(r['amount'] or 0) * float(r['price'] or 0)
			u['bought'] = min(u['bought'], r['bought'][:10])
	sitting_unused = sorted(({**u, 'amount': _r(u['amount']), 'value': _r(u['value'])} for u in unused.values()),
		key=lambda u: -u['value'])[:8]

	# The shopping list's missing products: a generic product counts its brands' stock, as grocy does
	below_min = [{'product': r['name'], 'short_by': _r(r['amount_missing'])}
		for r in db.query('SELECT name, amount_missing FROM stock_missing_products ORDER BY name COLLATE NOCASE LIMIT 10')]
	return {'due_in_7_days': due_soon[:10], 'past_due': past_due[:8], 'sitting_unused_60_days': sitting_unused,
		'below_minimum': below_min}
