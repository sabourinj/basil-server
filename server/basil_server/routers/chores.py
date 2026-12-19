"""/chores/... Port of grocy's ChoresApiController (without merge)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..context import Ctx
from ..deps import get_ctx, json_body
from ..query import filtered, query_list
from ..services import labels
from ..services.chores import ChoresService
from ..services.common import empty, filter_bool, is_iso_date, is_iso_datetime, is_numeric, now

router = APIRouter()


@router.get('/chores')
def current_chores(request: Request, ctx: Ctx = Depends(get_ctx)):
	rows = filtered(ctx.db, 'chores_current', query_list(request.query_params))
	return ChoresService(ctx).with_assigned_users(rows)


# Before /chores/{chore_id} routes so "executions" isn't read as a chore id
@router.post('/chores/executions/calculate-next-assignments', status_code=204)
def calculate_next_assignments(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	chore_id = body.get('chore_id')
	chore_id = int(float(chore_id)) if not empty(chore_id) and is_numeric(chore_id) else None
	with ctx.db.transaction():
		ChoresService(ctx).calculate_next_assignments(chore_id)
	return Response(status_code=204)


@router.post('/chores/executions/{execution_id}/undo', status_code=204)
def undo_execution(execution_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('CHORE_UNDO_EXECUTION')
	with ctx.db.transaction():
		ChoresService(ctx).undo_execution(execution_id)
	return Response(status_code=204)


@router.get('/chores/{chore_id}')
def chore_details(chore_id: int, ctx: Ctx = Depends(get_ctx)):
	return ChoresService(ctx).chore_details(chore_id)


@router.get('/chores/{chore_id}/printlabel')
def chore_print_label(chore_id: int, ctx: Ctx = Depends(get_ctx)):
	details = ChoresService(ctx).chore_details(chore_id)
	data = labels.label_data(ctx.config, {
		'chore': details['chore']['name'],
		'grocycode': labels.grocycode('c', chore_id),
		'details': details,
	})
	labels.print_now(ctx.config, data)
	return data


@router.post('/chores/{chore_id}/execute')
def track_execution(chore_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('CHORE_TRACK_EXECUTION')
	tracked_time = body.get('tracked_time')
	if not (is_iso_datetime(tracked_time) or is_iso_date(tracked_time)):
		tracked_time = now()
	skipped = filter_bool(body.get('skipped'))
	done_by = body.get('done_by')
	done_by = ctx.user_id if empty(done_by) else (int(float(done_by)) if is_numeric(done_by) else done_by)

	with ctx.db.transaction():
		log_id = ChoresService(ctx).track_chore(chore_id, tracked_time, done_by, skipped)
	return ctx.db.get('chores_log', log_id)
