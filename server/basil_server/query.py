"""grocy's list filtering: ?query[]=field<op>value, ?order=field:asc|desc, ?limit=, ?offset=

Ported from grocy's BaseApiController::QueryData / FilterData.
"""

from __future__ import annotations

import re

from .db import Database, quote_ident
from .errors import GrocyError

PATTERN_FIELD = r'[A-Za-z_][A-Za-z0-9_]+'
PATTERN_OPERATOR = r'!?(?:>=|<=|=|~|<|>|§)'
# grocy: [A-Za-z\p{L}\p{M}0-9*_.$#^| -\\]+  (note " -\\" is the ASCII range space..backslash)
PATTERN_VALUE = r'(?:[\w*.$#^| -\\]|[\u0300-\u036f])+'
FILTER = re.compile(f'(?P<field>{PATTERN_FIELD})(?P<op>{PATTERN_OPERATOR})(?P<value>{PATTERN_VALUE})')


def query_list(params) -> dict:
	"""Collects query[] (or query) values and the other options from Starlette's QueryParams."""
	return {
		'query': params.getlist('query[]') + params.getlist('query'),
		'order': params.get('order'),
		'limit': params.get('limit'),
		'offset': params.get('offset'),
	}


def build_where(filters: list[str]) -> tuple[list[str], list]:
	clauses, args = [], []
	for q in filters:
		m = FILTER.search(q)
		if not m:
			raise GrocyError('Invalid query')
		field, op, value = quote_ident(m['field']), m['op'], m['value']
		or_null = f' OR {field} IS NULL' if value.lower() == 'null' else ''
		if op == '=':
			clauses.append(f'({field} = ?{or_null})')
			args.append(value)
		elif op == '!=':
			clauses.append(f'({field} != ?{or_null})')
			args.append(value)
		elif op == '~':
			clauses.append(f'{field} LIKE ?')
			args.append(f'%{value}%')
		elif op == '!~':
			clauses.append(f'{field} NOT LIKE ?')
			args.append(f'%{value}%')
		elif op in ('<', '>', '<=', '>='):
			clauses.append(f'{field} {op} ?')
			args.append(value)
		elif op == '§':
			clauses.append(f'{field} REGEXP ?')
			args.append(value)
		else:
			raise GrocyError('Invalid query')
	return clauses, args


def filtered(db: Database, source: str, options: dict, base_where: str = '', base_args: list | None = None) -> list[dict]:
	"""SELECT * FROM <source> with grocy's filter/order/limit options applied.

	source is a table or view name (validated) or a parenthesized subquery.
	"""
	src = source if source.startswith('(') else quote_ident(source)
	clauses, args = build_where(options.get('query') or [])
	if base_where:
		clauses.insert(0, f'({base_where})')
		args = list(base_args or []) + args
	sql = f'SELECT * FROM {src} AS t'
	if clauses:
		sql += ' WHERE ' + ' AND '.join(clauses)

	order = options.get('order')
	if order:
		parts = order.split(':')
		direction = 'ASC'
		if len(parts) > 1:
			if parts[1] not in ('asc', 'desc'):
				raise GrocyError('Invalid sort order ' + parts[1])
			direction = parts[1].upper()
		sql += f' ORDER BY {quote_ident(parts[0])} {direction}'

	limit, offset = options.get('limit'), options.get('offset')
	if limit is not None or offset is not None:
		sql += ' LIMIT ? OFFSET ?'
		args += [_int(limit, -1), _int(offset, 0)]

	return db.query(sql, args)


def _int(v, default):
	try:
		return int(v)
	except (TypeError, ValueError):
		return default if v is None else 0
