"""/recipes/... A port of grocy's RecipesApiController. grocy's /tasks/... aren't served: Basil has no Tasks
(migration 9019), and Chores do their job."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..context import Ctx
from ..deps import get_ctx, json_body
from ..errors import GrocyError
from ..query import filtered, query_list
from ..services import labels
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
	labels.print_now(ctx.config, data)
	return data
