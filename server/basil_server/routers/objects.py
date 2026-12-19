"""/objects/{entity} and /userfields/{entity}/{objectId}. Port of GenericEntityApiController."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from .. import spec
from ..context import Ctx
from ..db import quote_ident
from ..deps import get_ctx, json_body
from ..errors import GrocyError, NotFound
from ..query import filtered, query_list
from ..services import userfields
from ..services.stock import StockService

router = APIRouter()


def _edit_permission(ctx: Ctx, entity: str, deleting: bool = False):
	if entity in ('shopping_list', 'shopping_lists'):
		ctx.require('SHOPPINGLIST_ITEMS_DELETE' if deleting else 'SHOPPINGLIST_ITEMS_ADD')
	elif entity in ('recipes', 'recipes_pos', 'recipes_nestings'):
		ctx.require('RECIPES')
	elif entity == 'meal_plan':
		ctx.require('RECIPES_MEALPLAN')
	elif entity == 'equipment':
		ctx.require('EQUIPMENT')
	elif entity == 'api_keys' and deleting:
		pass  # Checked against the key's owner below
	else:
		ctx.require('MASTER_DATA_EDIT')


def _userfield_ref(entity: str) -> str:
	return 'stock_id' if entity == 'stock' else 'id'


def _auto_add_missing(ctx: Ctx, entity: str):
	if entity == 'products' and ctx.users.setting_bool('shopping_list_auto_add_below_min_stock_amount'):
		StockService(ctx).add_missing_products_to_shopping_list(ctx.users.get_setting('shopping_list_auto_add_below_min_stock_amount_list_id'))


@router.get('/objects/{entity}')
def get_objects(entity: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	if entity not in spec.exposed_entities() or entity in spec.no_listing():
		raise GrocyError('Entity does not exist or is not exposed')

	rows = filtered(ctx.db, entity, query_list(request.query_params))

	if entity == 'userobjects':
		# A custom entity's values live under userentity-<name>; send them along so a client gets a whole
		# custom entity in one request instead of one /userfields request per row.
		userfields.attach_to_userobjects(ctx.db, rows)
		return rows

	fields = userfields.get_fields(ctx.db, entity)
	if fields:
		values = userfields.get_all_values_by_object(ctx.db, entity)
		defaults = {f['name']: None for f in fields}
		ref = _userfield_ref(entity)
		for row in rows:
			row['userfields'] = {**defaults, **values.get(str(row.get(ref)), {})}
	return rows


@router.get('/objects/{entity}/{object_id}')
def get_object(entity: str, object_id: str, ctx: Ctx = Depends(get_ctx)):
	if entity not in spec.exposed_entities() or entity in spec.no_listing():
		raise GrocyError('Entity does not exist or is not exposed')
	row = ctx.db.get(entity, object_id)
	if row is None:
		raise NotFound('Object not found')
	if entity == 'userobjects':
		userfields.attach_to_userobjects(ctx.db, [row])
		return row
	values = userfields.get_values(ctx.db, entity, row.get(_userfield_ref(entity)))
	row['userfields'] = values or None
	return row


@router.post('/objects/{entity}')
def add_object(entity: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	_edit_permission(ctx, entity)
	if entity not in spec.exposed_entities() or entity in spec.no_edit():
		raise GrocyError('Entity does not exist or is not exposed')
	if entity in spec.edit_requires_admin():
		ctx.require('ADMIN')
	with ctx.db.transaction():
		new_id = ctx.db.insert(entity, body)
		_auto_add_missing(ctx, entity)
	return {'created_object_id': new_id}


@router.put('/objects/{entity}/{object_id}', status_code=204)
def edit_object(entity: str, object_id: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	_edit_permission(ctx, entity)
	if entity not in spec.exposed_entities() or entity in spec.no_edit():
		raise GrocyError('Entity does not exist or is not exposed')
	if entity in spec.edit_requires_admin():
		ctx.require('ADMIN')
	with ctx.db.transaction():
		if ctx.db.get(entity, object_id) is None:
			raise GrocyError('Object not found')
		ctx.db.update(entity, object_id, body)
		_auto_add_missing(ctx, entity)
	return Response(status_code=204)


@router.delete('/objects/{entity}/{object_id}', status_code=204)
def delete_object(entity: str, object_id: str, ctx: Ctx = Depends(get_ctx)):
	_edit_permission(ctx, entity, deleting=True)
	if entity not in spec.exposed_entities() or entity in spec.no_delete():
		raise GrocyError('Invalid entity')
	if entity in spec.edit_requires_admin():
		ctx.require('ADMIN')
	with ctx.db.transaction():
		row = ctx.db.get(entity, object_id)
		if row is None:
			raise GrocyError('Object not found')
		if entity == 'api_keys' and row.get('user_id') != ctx.user_id:
			ctx.require('ADMIN')
		ctx.db.execute(f'DELETE FROM {quote_ident(entity)} WHERE id = ?', [object_id])
	return Response(status_code=204)


@router.get('/userfields/{entity}/{object_id}')
def get_userfields(entity: str, object_id: str, ctx: Ctx = Depends(get_ctx)):
	return userfields.get_values(ctx.db, entity, object_id)


@router.put('/userfields/{entity}/{object_id}', status_code=204)
def set_userfields(entity: str, object_id: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('MASTER_DATA_EDIT')
	with ctx.db.transaction():
		userfields.set_values(ctx.db, entity, object_id, body)
	return Response(status_code=204)
