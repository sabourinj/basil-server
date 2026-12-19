"""/recipes/... and /tasks/... Ports of grocy's RecipesApiController and TasksApiController."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..context import Ctx
from ..deps import get_ctx, json_body
from ..errors import GrocyError
from ..query import filtered, query_list
from ..services import labels
from ..services.common import is_iso_datetime, now
from ..services.recipes import RecipesService

router = APIRouter()


# ---------------------------------------------------------------------- recipes

@router.get('/recipes/fulfillment')
def all_fulfillment(request: Request, ctx: Ctx = Depends(get_ctx)):
	return filtered(ctx.db, 'recipes_resolved', query_list(request.query_params))


@router.get('/recipes/{recipe_id}/fulfillment')
def recipe_fulfillment(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	row = ctx.db.one('SELECT * FROM recipes_resolved WHERE recipe_id = ?', [recipe_id])
	if row is None:
		raise GrocyError('Recipe does not exist')
	return row


@router.post('/recipes/{recipe_id}/add-not-fulfilled-products-to-shoppinglist', status_code=204)
def add_not_fulfilled(recipe_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_ADD')
	with ctx.db.transaction():
		RecipesService(ctx).add_not_fulfilled_products_to_shopping_list(recipe_id, body.get('excludedProductIds'))
	return Response(status_code=204)


@router.post('/recipes/{recipe_id}/consume', status_code=204)
def consume_recipe(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('STOCK_CONSUME')
	with ctx.db.transaction():
		RecipesService(ctx).consume_recipe(recipe_id)
	return Response(status_code=204)


@router.post('/recipes/{recipe_id}/copy')
def copy_recipe(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	with ctx.db.transaction():
		new_id = RecipesService(ctx).copy_recipe(recipe_id)
	return {'created_object_id': new_id}


@router.get('/recipes/{recipe_id}/printlabel')
def recipe_print_label(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	recipe = ctx.db.get('recipes', recipe_id)
	if recipe is None:
		raise GrocyError('Recipe does not exist')
	data = labels.label_data(ctx.config, {
		'recipe': recipe['name'],
		'grocycode': labels.grocycode('r', recipe_id),
		'details': recipe,
	})
	labels.maybe_print(ctx.config, data, only_if_feature_enabled=False)
	return data


# ---------------------------------------------------------------------- tasks

@router.get('/tasks')
def current_tasks(request: Request, ctx: Ctx = Depends(get_ctx)):
	rows = filtered(ctx.db, 'tasks_current', query_list(request.query_params))
	users = {u['id']: u for u in ctx.db.query('SELECT * FROM users_dto')}
	categories = {c['id']: c for c in ctx.db.query('SELECT * FROM task_categories WHERE active = 1')}
	for t in rows:
		t['assigned_to_user'] = users.get(t.get('assigned_to_user_id')) if t.get('assigned_to_user_id') else None
		t['category'] = categories.get(t.get('category_id')) if t.get('category_id') else None
	return rows


def _require_task(ctx: Ctx, task_id: int):
	if ctx.db.get('tasks', task_id) is None:
		raise GrocyError('Task does not exist')


@router.post('/tasks/{task_id}/complete', status_code=204)
def complete_task(task_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('TASKS_MARK_COMPLETED')
	done_time = body['done_time'] if is_iso_datetime(body.get('done_time')) else now()
	with ctx.db.transaction():
		_require_task(ctx, task_id)
		ctx.db.update('tasks', task_id, {'done': 1, 'done_timestamp': done_time})
	return Response(status_code=204)


@router.post('/tasks/{task_id}/undo', status_code=204)
def undo_task(task_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('TASKS_UNDO_EXECUTION')
	with ctx.db.transaction():
		_require_task(ctx, task_id)
		ctx.db.update('tasks', task_id, {'done': 0, 'done_timestamp': None})
	return Response(status_code=204)
