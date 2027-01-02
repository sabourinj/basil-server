"""Dashboards (feature "dashboards"): figures over a period, each beside the period of the same length just
before it, so the apps can show whether things are getting better.

One section for stock, read from stock_log, and one for each custom entity turned on for the dashboard
(userentities.show_on_dashboard, migration 9028). A section is a list of KPIs and a list of charts, already
named in the apps' words, so Basil Web and Basil for Android show the same thing:

* a KPI: {"key", "label", "kind" (money, percent, count or amount), "value", "previous", "better" (up, down or
  null: which way is good), "unit", "detail"}. A value is null where there's nothing to work it out from.
* a chart: {"key", "title", "type", "kind"}; "bars" has "series" [{"label", "values"}], one value per bucket
  of the period, stacked; "breakdown" has "rows" [{"label", "value"}], biggest first.

Stock figures, by stock entry (a purchase is one entry, however much it was):
* Spent: each purchase's amount × its price. Undone bookings are left out.
* Used: entries some of which were consumed, not thrown out, in the period. Thrown out: entries some of
  which were consumed as spoiled. Thrown out, as a share: of the entries finished (used or thrown out).
* Used in time: of the entries with a due date that were used or thrown out, the ones only ever used, and
  on or before that date.
* Shared with Open Food Facts (sabourinj/Basil#54), where the server has an OFF account or has shared before:
  the barcodes that got something (sent or partial) from basil_off_contributions (migration 9044), on the OFF
  server in use, so tries on staging don't count toward production. The detail adds the photos and the total.
"""

from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict

from ..db import Database
from ..errors import GrocyError
from . import field_log, module_access

NEVER = '2999-12-31'  # grocy's "never overdue"
LIST_TYPES = ('preset-list', 'preset-checklist')
TOP = 5
MONTHS = ('Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec')


# ------------------------------------------------------------------------------------------- the period

def period(days, to=None) -> dict:
	"""The period's days and its buckets: by day up to two weeks, by week (from Monday) up to four
	months, by month beyond."""
	try:
		days = int(days)
	except (TypeError, ValueError):
		raise GrocyError('days must be a number of days')
	if not 1 <= days <= 731:
		raise GrocyError('days must be from 1 to 731')
	if to in (None, ''):
		end = dt.date.today()
	else:
		try:
			end = dt.date.fromisoformat(str(to))
		except ValueError:
			raise GrocyError('to must be a date, YYYY-MM-DD')
	start = end - dt.timedelta(days=days - 1)
	prev_end = start - dt.timedelta(days=1)
	prev_start = prev_end - dt.timedelta(days=days - 1)
	unit = 'day' if days <= 14 else 'week' if days <= 120 else 'month'
	buckets = []
	d = start
	while d <= end:
		if unit == 'day':
			nxt = d + dt.timedelta(days=1)
		elif unit == 'week':
			nxt = d + dt.timedelta(days=7 - d.weekday())
		else:
			nxt = (d.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
		last = min(nxt - dt.timedelta(days=1), end)
		label = MONTHS[d.month - 1] if unit == 'month' else f'{MONTHS[d.month - 1]} {d.day}'
		buckets.append({'start': d.isoformat(), 'end': last.isoformat(), 'label': label})
		d = nxt
	return {'days': days, 'from': start.isoformat(), 'to': end.isoformat(), 'previous_from': prev_start.isoformat(),
		'previous_to': prev_end.isoformat(), 'bucket': unit, 'buckets': buckets}


def _bucket_of(p: dict):
	starts = [b['start'] for b in p['buckets']]

	def index(day: str | None) -> int | None:
		if not day or day < p['from'] or day > p['to']:
			return None
		i = 0
		while i + 1 < len(starts) and starts[i + 1] <= day:
			i += 1
		return i
	return index


def _num(v) -> int | float:
	v = round(float(v or 0), 2)
	return int(v) if v.is_integer() else v


def _share(part: int, whole: int):
	return None if not whole else round(100.0 * part / whole, 1)


def kpi(key, label, kind, value, previous, better=None, unit=None, detail=None) -> dict:
	return {'key': key, 'label': label, 'kind': kind, 'value': value, 'previous': previous, 'better': better,
		'unit': unit, 'detail': detail}


def _breakdown(counts: dict, top: int = TOP, rest: str | None = 'Everything else') -> list[dict]:
	rows = sorted(((k, v) for k, v in counts.items() if v), key=lambda kv: (-kv[1], str(kv[0]).lower()))
	out = [{'label': k, 'value': _num(v)} for k, v in rows[:top]]
	if rest and len(rows) > top:
		out.append({'label': rest, 'value': _num(sum(v for _, v in rows[top:]))})
	return out


# ----------------------------------------------------------------------------------------------- stock

def _purchases(db: Database, start: str, end: str) -> list[dict]:
	return db.query('''SELECT l.product_id, l.amount, l.price, COALESCE(l.purchased_date, date(l.row_created_timestamp)) AS day,
			COALESCE(p.name, d.name) AS product, g.name AS grp
		FROM stock_log l LEFT JOIN products p ON p.id = l.product_id
			LEFT JOIN basil_removed_products d ON d.id = l.product_id AND p.id IS NULL  -- e.g. a leftover, once eaten (9036)
			LEFT JOIN product_groups g ON g.id = COALESCE(p.product_group_id, d.product_group_id)
		WHERE l.transaction_type = 'purchase' AND l.undone = 0
			AND COALESCE(l.purchased_date, date(l.row_created_timestamp)) BETWEEN ? AND ?''', [start, end])


def _consumes(db: Database, start: str, end: str) -> list[dict]:
	return db.query('''SELECT l.stock_id, l.product_id, l.amount, l.price, l.spoiled, l.best_before_date,
			COALESCE(l.used_date, date(l.row_created_timestamp)) AS day, COALESCE(p.name, d.name) AS product
		FROM stock_log l LEFT JOIN products p ON p.id = l.product_id
			LEFT JOIN basil_removed_products d ON d.id = l.product_id AND p.id IS NULL
		WHERE l.transaction_type = 'consume' AND l.undone = 0
			AND COALESCE(l.used_date, date(l.row_created_timestamp)) BETWEEN ? AND ?''', [start, end])


def _stock_figures(db: Database, start: str, end: str) -> dict:
	bought = _purchases(db, start, end)
	spent = sum(float(r['amount'] or 0) * float(r['price'] or 0) for r in bought)
	entries: dict = {}
	for r in _consumes(db, start, end):
		e = entries.setdefault(r['stock_id'] or f'row-{id(r)}', {'used': False, 'thrown': False, 'late': False,
			'due': None, 'product': r['product'] or 'A product', 'value': 0.0})
		if r['best_before_date'] and str(r['best_before_date'])[:10] < NEVER:
			e['due'] = str(r['best_before_date'])[:10]
		if int(r['spoiled'] or 0):
			e['thrown'] = True
			e['value'] += -float(r['amount'] or 0) * float(r['price'] or 0)
		else:
			e['used'] = True
			if e['due'] and r['day'] > e['due']:
				e['late'] = True
	thrown = [e for e in entries.values() if e['thrown']]
	dated = [e for e in entries.values() if e['due']]
	in_time = [e for e in dated if e['used'] and not e['thrown'] and not e['late']]
	return {'spent': spent, 'bought': len(bought), 'used': sum(1 for e in entries.values() if e['used']),
		'thrown': len(thrown), 'finished': len(entries), 'thrown_value': sum(e['value'] for e in thrown),
		'dated': len(dated), 'in_time': len(in_time), 'purchases': bought, 'entries': entries}


def _off_figures(db: Database, host: str, start: str, end: str) -> dict:
	rows = db.query('''SELECT barcode, images FROM basil_off_contributions
		WHERE server = ? AND status IN ('sent', 'partial') AND date(created) BETWEEN ? AND ?''', [host, start, end])
	photos = 0
	for r in rows:
		try:
			photos += len(json.loads(r['images'] or '{}') or {})
		except (TypeError, ValueError):
			pass
	return {'products': len({r['barcode'] for r in rows}), 'photos': photos}


def off_kpi(db: Database, p: dict, host: str) -> dict | None:
	"""Shared with Open Food Facts: barcodes in the period, beside the one before; None if nothing was ever shared
	and the server has no account."""
	now = _off_figures(db, host, p['from'], p['to'])
	was = _off_figures(db, host, p['previous_from'], p['previous_to'])
	total = db.scalar('''SELECT COUNT(DISTINCT barcode) FROM basil_off_contributions
		WHERE server = ? AND status IN ('sent', 'partial')''', [host]) or 0
	photos = f"{now['photos']} {'photo' if now['photos'] == 1 else 'photos'}"
	return kpi('off_shared', 'Shared with Open Food Facts', 'count', now['products'], was['products'], 'up',
		detail=f'{photos} · {total} in all')


def stock_section(db: Database, p: dict, off_host: str | None = None) -> dict:
	now = _stock_figures(db, p['from'], p['to'])
	was = _stock_figures(db, p['previous_from'], p['previous_to'])
	kpis = [
		kpi('spent', 'Spent', 'money', _num(now['spent']), _num(was['spent']), 'down',
			detail=f"{now['bought']} {'purchase' if now['bought'] == 1 else 'purchases'}"),
		kpi('thrown_out', 'Thrown out', 'percent', _share(now['thrown'], now['finished']), _share(was['thrown'], was['finished']),
			'down', detail=f"{now['thrown']} of {now['finished']} things finished"),
		kpi('thrown_out_value', 'Money thrown out', 'money', _num(now['thrown_value']), _num(was['thrown_value']), 'down'),
		kpi('used_in_time', 'Used in time', 'percent', _share(now['in_time'], now['dated']), _share(was['in_time'], was['dated']),
			'up', detail=f"{now['in_time']} of {now['dated']} things with a date"),
		kpi('bought', 'Bought', 'count', now['bought'], was['bought']),
		kpi('used', 'Used', 'count', now['used'], was['used']),
	]
	if off_host:
		kpis.append(off_kpi(db, p, off_host))

	index = _bucket_of(p)
	n = len(p['buckets'])
	spent = [0.0] * n
	for r in now['purchases']:
		i = index(r['day'])
		if i is not None:
			spent[i] += float(r['amount'] or 0) * float(r['price'] or 0)
	# Each entry in the bucket of its last consume: counted once, as used or thrown out
	used, thrown = [0] * n, [0] * n
	last_day: dict = {}
	for r in _consumes(db, p['from'], p['to']):
		key = r['stock_id'] or ''
		if r['day'] >= last_day.get(key, ''):
			last_day[key] = r['day']
	for key, e in now['entries'].items():
		i = index(last_day.get(key))
		if i is not None:
			(thrown if e['thrown'] else used)[i] += 1

	by_group: dict = defaultdict(float)
	for r in now['purchases']:
		by_group[r['grp'] or 'No group'] += float(r['amount'] or 0) * float(r['price'] or 0)
	thrown_most: dict = defaultdict(int)
	for e in now['entries'].values():
		if e['thrown']:
			thrown_most[e['product']] += 1

	charts = [
		{'key': 'spent', 'title': 'Spent', 'type': 'bars', 'kind': 'money', 'series': [{'label': 'Spent', 'values': [_num(v) for v in spent]}]},
		{'key': 'used_thrown', 'title': 'Used and thrown out', 'type': 'bars', 'kind': 'count',
			'series': [{'label': 'Used', 'values': used}, {'label': 'Thrown out', 'values': thrown}]},
		{'key': 'spent_by_group', 'title': 'Spent by group', 'type': 'breakdown', 'kind': 'money', 'rows': _breakdown(by_group)},
		{'key': 'thrown_most', 'title': 'Thrown out most', 'type': 'breakdown', 'kind': 'count', 'rows': _breakdown(thrown_most, rest=None)},
	]
	return {'key': 'stock', 'title': 'Stock', 'entity_id': None, 'kpis': kpis, 'charts': charts}


# ------------------------------------------------------------------------------------- custom entities

def _people(db: Database) -> dict:
	return {p['id']: p['name'] for p in field_log.people(db)}


def _who(people: dict, user_id) -> str:
	return 'Before the log' if user_id is None else people.get(user_id, 'Someone')


def entity_section(db: Database, entity: dict, p: dict) -> dict:
	name = 'userentity-' + entity['name']
	fields = db.query('SELECT * FROM userfields WHERE entity = ? ORDER BY sort_number, name COLLATE NOCASE', [name])
	index = _bucket_of(p)
	n = len(p['buckets'])

	def added(start, end):
		return db.query('SELECT id, date(row_created_timestamp) AS day FROM userobjects WHERE userentity_id = ? '
			'AND date(row_created_timestamp) BETWEEN ? AND ?', [entity['id'], start, end])
	now_items, was_items = added(p['from'], p['to']), added(p['previous_from'], p['previous_to'])
	kpis = [kpi('added', 'Added', 'count', len(now_items), len(was_items), 'up')]
	per_bucket = [0] * n
	for r in now_items:
		i = index(r['day'])
		if i is not None:
			per_bucket[i] += 1
	charts = [{'key': 'added', 'title': 'Added', 'type': 'bars', 'kind': 'count', 'series': [{'label': 'Added', 'values': per_bucket}]}]

	people = _people(db)
	for f in fields:
		lg = field_log.setting(f)
		if not lg:
			continue
		caption = f['caption'] or f['name']
		unit = lg.get('unit') or None

		def logged(start, end):
			return db.query("SELECT user_id, amount, date(at) AS day FROM basil_field_log WHERE field_id = ? AND date(at) BETWEEN ? AND ?",
				[f['id'], start, end])
		rows, before = logged(p['from'], p['to']), logged(p['previous_from'], p['previous_to'])
		kpis.append(kpi(f'log:{f["id"]}', caption, 'amount', _num(sum(float(r['amount']) for r in rows)),
			_num(sum(float(r['amount']) for r in before)), 'up', unit=unit,
			detail=f"{len(rows)} {'entry' if len(rows) == 1 else 'entries'}"))
		series: dict = {}
		totals: dict = defaultdict(float)
		for r in rows:
			who = _who(people, r['user_id'])
			totals[who] += float(r['amount'])
			i = index(r['day'])
			if i is not None:
				series.setdefault(who, [0.0] * n)[i] += float(r['amount'])
		order = [k for k, _ in sorted(totals.items(), key=lambda kv: -kv[1])]
		charts.append({'key': f'log:{f["id"]}', 'title': caption, 'type': 'bars', 'kind': 'amount', 'unit': unit,
			'series': [{'label': who, 'values': [_num(v) for v in series[who]]} for who in order if who in series]})
		charts.append({'key': f'log:{f["id"]}:people', 'title': f'{caption} by person', 'type': 'breakdown', 'kind': 'amount',
			'unit': unit, 'rows': _breakdown(totals, top=len(totals) or 1, rest=None)})

	ids = [r['id'] for r in now_items]
	for f in fields:
		if f['type'] not in LIST_TYPES:
			continue
		counts: dict = defaultdict(int)
		if ids:
			for r in db.query('SELECT value FROM userfield_values WHERE field_id = ? AND object_id IN (%s)' % ','.join('?' * len(ids)),
					[f['id'], *[str(i) for i in ids]]):
				for v in (str(r['value'] or '').split(',') if f['type'] == 'preset-checklist' else [str(r['value'] or '')]):
					if v.strip():
						counts[v.strip()] += 1
		charts.append({'key': f'list:{f["id"]}', 'title': f'Added by {(f["caption"] or f["name"]).lower()}', 'type': 'breakdown',
			'kind': 'count', 'rows': _breakdown(counts, top=8)})
	return {'key': module_access.entity_module(entity['id']), 'title': entity.get('caption') or entity['name'],
		'entity_id': entity['id'], 'kpis': kpis, 'charts': charts}


# ------------------------------------------------------------------------------------------------ all

def _off_host(ctx) -> str | None:
	"""The OFF server to count for, where the server has an account or has shared before (the figure stays after
	the account is removed)."""
	from . import off_contribute
	host = off_contribute.server(ctx.config)
	if off_contribute.configured(ctx.config):
		return host
	row = ctx.db.one("SELECT 1 AS x FROM basil_off_contributions WHERE server = ? AND status IN ('sent', 'partial') LIMIT 1", [host])
	return host if row else None


def dashboard(ctx, days=30, to=None) -> dict:
	"""What the caller may see: stock if they can view it (and the server has it on), and each entity on the
	dashboard that they can view."""
	p = period(days, to)
	sections = []
	if ctx.config['FEATURE_FLAG_STOCK'] and module_access.at_least(ctx.users.module_level('stock'), 'view'):
		sections.append(stock_section(ctx.db, p, _off_host(ctx)))
	for e in ctx.db.query('SELECT * FROM userentities WHERE show_on_dashboard = 1 ORDER BY COALESCE(caption, name) COLLATE NOCASE'):
		if module_access.at_least(ctx.users.module_level(module_access.entity_module(e['id'])), 'view'):
			sections.append(entity_section(ctx.db, e, p))
	return {**p, 'currency': ctx.config['CURRENCY'], 'sections': sections}
