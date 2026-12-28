"""/chores/... Port of grocy's ChoresApiController (without merge)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..context import Ctx
from ..deps import get_ctx, json_body
from ..errors import GrocyError
from ..query import filtered, query_list
from ..services import labels
from ..services.chores import ChoresService
from ..services.common import empty, filter_bool, is_iso_date, is_iso_datetime, is_numeric, now

router = APIRouter()


def _mine(ctx: Ctx) -> bool:
	"""Whether the caller has Mine on Chores (services/module_access.py): only their own chores to check off."""
	return ctx.users.module_level('chores') == 'mine'


@router.get('/chores')
def current_chores(request: Request, ctx: Ctx = Depends(get_ctx)):
	rows = filtered(ctx.db, 'chores_current', query_list(request.query_params))
	return ChoresService(ctx).with_assigned_users(rows)


# Before /chores/{chore_id} routes so "executions" isn't read as a chore id
@router.post('/chores/executions/calculate-next-assignments', status_code=204)
def calculate_next_assignments(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	# Changes whose turn it is, so it needs Edit on Chores, as checking one off does (not View or Mine)
	ctx.require('CHORE_TRACK_EXECUTION')
	chore_id = body.get('chore_id')
	chore_id = int(float(chore_id)) if not empty(chore_id) and is_numeric(chore_id) else None
	with ctx.db.transaction():
		ChoresService(ctx).calculate_next_assignments(chore_id)
	return Response(status_code=204)


@router.post('/chores/executions/{execution_id}/undo', status_code=204)
def undo_execution(execution_id: int, ctx: Ctx = Depends(get_ctx)):
	if _mine(ctx):
		# Mine undoes only its own check-offs: by then the chore has usually moved on to someone else
		row = ctx.db.get('chores_log', execution_id)
		if row is None or row.get('done_by_user_id') != ctx.user_id:
			raise GrocyError('You can only undo chores you checked off', 403)
	else:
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
	mine = _mine(ctx)
	if not mine:
		ctx.require('CHORE_TRACK_EXECUTION')
	tracked_time = body.get('tracked_time')
	if not (is_iso_datetime(tracked_time) or is_iso_date(tracked_time)):
		tracked_time = now()
	skipped = filter_bool(body.get('skipped'))
	done_by = body.get('done_by')
	done_by = ctx.user_id if empty(done_by) else (int(float(done_by)) if is_numeric(done_by) else done_by)
	if mine:
		# Mine (services/module_access.py): check off, now or at a time, a chore assigned to you, as yourself
		chore = ctx.db.get('chores', chore_id)
		if chore is None:
			raise GrocyError('Chore does not exist')
		if chore.get('next_execution_assigned_to_user_id') != ctx.user_id:
			raise GrocyError('You can only check off chores assigned to you', 403)
		if skipped:
			raise GrocyError("You can check off your chores, but not skip them", 403)
		if done_by != ctx.user_id:
			raise GrocyError('You can only check off chores as yourself', 403)

	with ctx.db.transaction():
		log_id = ChoresService(ctx).track_chore(chore_id, tracked_time, done_by, skipped)
	return ctx.db.get('chores_log', log_id)
