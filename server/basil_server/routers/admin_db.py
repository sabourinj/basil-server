"""The database viewer's routes, for the page at /database. ADMIN only, read-only, secrets hidden
(see services/db_viewer.py).

	GET    /api/admin/db/tables           tables and views, their columns, and row counts for tables
	GET    /api/admin/db/tables/{name}?limit=50&offset=0&order=name:asc&query[]=name~milk&search=text
	                                      one page of a table or view
	POST   /api/admin/db/sql              {"sql": "SELECT ..."}: one read-only statement, first 1000 rows
"""

from __future__ import annotations

from contextlib import contextmanager

from fastapi import APIRouter, Depends, Request

from ..apidoc import DbObject, DbPage, Sql, SqlResult, doc, query
from ..context import Ctx
from ..deps import get_ctx, json_body
from ..services.db_viewer import Viewer

router = APIRouter(prefix='/admin/db')


@contextmanager
def _viewer(ctx: Ctx):
	ctx.require('ADMIN')
	viewer = Viewer(ctx.config.db_path, ctx.db._grocy_user_setting)
	try:
		yield viewer
	finally:
		viewer.close()


def _int(value, default: int) -> int:
	try:
		return int(value)
	except (TypeError, ValueError):
		return default


@router.get('/tables', **doc(list[DbObject], tag='Database', summary='Tables and views, their columns, and row counts (ADMIN)', errors=(401, 403)))
def tables(ctx: Ctx = Depends(get_ctx)):
	with _viewer(ctx) as v:
		return v.objects()


@router.get('/tables/{name}', **doc(DbPage, tag='Database', summary='One page of a table or view, secrets hidden (ADMIN)', errors=(400, 401, 403, 404), params=[
	query('limit', 'Rows on the page (50)', {'type': 'integer'}), query('offset', 'Rows to skip', {'type': 'integer'}),
	query('order', 'column:asc or column:desc'), query('query[]', "Filters, as grocy's: name~milk", {'type': 'array', 'items': {'type': 'string'}}),
	query('search', 'Text to find in any column')]))
def table_rows(name: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	params = request.query_params
	with _viewer(ctx) as v:
		return v.browse(name,
			filters=params.getlist('query[]') + params.getlist('query'),
			search=params.get('search', ''),
			order=params.get('order') or None,
			limit=_int(params.get('limit'), 50),
			offset=_int(params.get('offset'), 0))


@router.post('/sql', **doc(SqlResult, body=Sql, tag='Database', summary='Run one read-only statement: the first 1000 rows (ADMIN)'))
def run_sql(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	with _viewer(ctx) as v:
		return v.sql(str(body.get('sql') or ''))
