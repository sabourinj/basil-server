"""/objects/{entity} and /userfields/{entity}/{objectId}. Port of GenericEntityApiController."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from .. import spec
from ..context import Ctx
from ..db import quote_ident
from ..deps import get_ctx, json_body
from ..errors import GrocyError, NotFound
from ..query import filtered, query_list
from ..services import field_log, field_lookup, gs1, item_codes, leftover_pictures, module_access, people_field, product_review, school_menus, userfields, variable_measure
from ..services.files import FilesService
from ..services.stock import StockService

router = APIRouter()


def _entity_of_userfields(ctx: Ctx, entity: str) -> str | None:
	"""The module whose userfields these are: 'userentity-<name>' is that custom entity's."""
	if entity.startswith('userentity-'):
		row = ctx.db.one('SELECT id FROM userentities WHERE name = ?', [entity[len('userentity-'):]])
		return module_access.entity_module(row['id']) if row else None
	known = module_access.ENTITIES.get(entity)
	return known[0] if known else None


def _userobject_module(ctx: Ctx, body: dict | None, object_id=None) -> str | None:
	entity_id = (body or {}).get('userentity_id')
	if entity_id is None and object_id is not None:
		row = ctx.db.get('userobjects', object_id)
		entity_id = row.get('userentity_id') if row else None
	return module_access.entity_module(entity_id) if entity_id is not None else None


def _read_permission(ctx: Ctx, entity: str):
	"""None on a module hides its tables (services/module_access.py)."""
	known = module_access.ENTITIES.get(entity)
	if not known or known[1] is None:
		return
	module, level = known[0], known[1]
	if module_access.at_least(ctx.users.module_level(module), level):
		return
	for other in module_access.ALSO_READABLE_FROM.get(entity, ()):
		if module_access.at_least(ctx.users.module_level(other), level):
			return
	ctx.require_module(module, level)


def _edit_permission(ctx: Ctx, entity: str, deleting: bool = False, body: dict | None = None, object_id=None):
	known = module_access.ENTITIES.get(entity)
	if known:
		level = known[3] if deleting else known[2]
		if level:
			ctx.require_module(known[0], level)
	elif entity == 'userobjects':
		if object_id is not None and body is None and not deleting:
			# Changing an item: Edit on its entity, or Mine and the item names the user
			row = ctx.db.get('userobjects', object_id)
			if row:
				ctx.users.require_item(row)
				return
		module = _userobject_module(ctx, body, object_id)
		if module:
			ctx.require_module(module, 'edit')
		else:
			ctx.require('ADMIN')
	elif entity == 'userentities':
		# A new custom entity is an admin's to make; an existing one, its managers' to change
		if object_id is None:
			ctx.require('ADMIN')
		else:
			ctx.require_module(module_access.entity_module(object_id), 'manage')
	elif entity == 'userfields':
		target = (body or {}).get('entity')
		if target is None and object_id is not None:
			row = ctx.db.get('userfields', object_id)
			target = row.get('entity') if row else None
		module = _entity_of_userfields(ctx, target) if target else None
		if module:
			ctx.require_module(module, 'manage')
		else:
			ctx.require('ADMIN')
	elif entity == 'api_keys' and deleting:
		pass  # Checked against the key's owner below
	else:
		ctx.require('MASTER_DATA_EDIT')


def _visible_userobjects(ctx: Ctx, rows: list[dict]) -> list[dict]:
	if ctx.users.is_admin():
		return rows
	seen = {}
	def ok(entity_id):
		if entity_id not in seen:
			seen[entity_id] = module_access.at_least(ctx.users.module_level(module_access.entity_module(entity_id)), 'view')
		return seen[entity_id]
	return [r for r in rows if ok(r.get('userentity_id'))]


def _flag(v):
	return 1 if v in (1, True, '1', 'true') else 0 if v in (0, False, None, '', '0', 'false') else v


def _clean_userfield(entity: str, body: dict):
	"""Basil's settings on custom fields (migrations 9012, 9015 and 9024), custom entities (9015, 9018, 9027 and 9028)
	and meal periods (9027),
	checked: lookup is saved as its JSON text, a code prefix in capitals without its dash."""
	if entity == 'userentities':
		if 'code_prefix' in body:
			body['code_prefix'] = item_codes.clean_prefix(body['code_prefix'])
		if 'code_next' in body:
			body['code_next'] = item_codes.clean_next(body['code_next'])
		for key in ('codes_on_cards', 'print_labels', 'show_on_dashboard'):
			if key in body:
				body[key] = _flag(body[key])
	if entity == 'meal_plan_sections' and 'suggest' in body:
		body['suggest'] = _flag(body['suggest'])  # migration 9027
	if entity != 'userfields':
		return
	if 'lookup' in body:
		body['lookup'] = field_lookup.clean_setting(body['lookup'])
	if 'log' in body:
		body['log'] = field_log.clean_setting(body['log'])
	for key in ('scan_barcode', 'on_label'):
		if key in body:
			body[key] = _flag(body[key])


def _userfield_ref(entity: str) -> str:
	return 'stock_id' if entity == 'stock' else 'id'


def _gs1_to_gtin(body: dict):
	"""A GS1 QR or Data Matrix code saved as a barcode is saved as the GTIN inside, the form every scan of
	the product finds (services/gs1.py)."""
	gtin = gs1.gtin_of(str(body.get('barcode') or '')) if 'barcode' in body else None
	if gtin is not None:
		body['barcode'] = gtin


def _check_store_label(ctx: Ctx, row: dict):
	"""A store label's item belongs to one product: every package of it scans to that product, so a
	second product can't take another package's barcode."""
	try:
		product_id = int(row.get('product_id'))
	except (TypeError, ValueError):
		product_id = None
	other = variable_measure.find(ctx.db, str(row.get('barcode') or ''), exclude_product_id=product_id)
	if other is not None:
		product = ctx.db.get('products', other['product_id']) or {}
		raise GrocyError(f"This store label's item is already {product.get('name') or 'another product'}'s "
			f'(barcode {other["barcode"]}), and every package of it scans to that product')


def _auto_add_missing(ctx: Ctx, entity: str):
	if entity == 'products' and ctx.users.setting_bool('shopping_list_auto_add_below_min_stock_amount'):
		StockService(ctx).add_missing_products_to_shopping_list(ctx.users.get_setting('shopping_list_auto_add_below_min_stock_amount_list_id'))


@router.get('/objects/{entity}')
def get_objects(entity: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	if entity not in spec.exposed_entities() or entity in spec.no_listing():
		raise GrocyError('Entity does not exist or is not exposed')

	_read_permission(ctx, entity)
	rows = filtered(ctx.db, entity, query_list(request.query_params))
	if entity == 'userentities' and not ctx.users.is_admin():
		rows = [r for r in rows if module_access.at_least(ctx.users.module_level(module_access.entity_module(r['id'])), 'view')]

	if entity == 'userobjects':
		rows = _visible_userobjects(ctx, rows)
		# A custom entity's values live under userentity-<name>; send them along so a client gets a whole
		# custom entity in one request instead of one /userfields request per row.
		userfields.attach_to_userobjects(ctx.db, rows)
		# ...and each item's label code (migration 9015)
		have = item_codes.codes(ctx.db)
		for row in rows:
			row['basil_code'] = have.get(row.get('id'))
		return rows

	if entity == 'meal_plan':
		school_menus.mark(ctx.db, rows, config=ctx.config)  # "basil_school": the school menu's own (migration 9020)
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
	_read_permission(ctx, entity)
	row = ctx.db.get(entity, object_id)
	if row is None:
		raise NotFound('Object not found')
	if entity == 'userentities':
		ctx.require_module(module_access.entity_module(row['id']), 'view')
	if entity == 'userobjects':
		ctx.require_module(module_access.entity_module(row.get('userentity_id')), 'view')
		userfields.attach_to_userobjects(ctx.db, [row])
		row['basil_code'] = item_codes.code_of(ctx.db, row['id'])
		return row
	if entity == 'meal_plan':
		school_menus.mark(ctx.db, [row], config=ctx.config)
	values = userfields.get_values(ctx.db, entity, row.get(_userfield_ref(entity)))
	row['userfields'] = values or None
	return row


@router.post('/objects/{entity}')
def add_object(entity: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	_edit_permission(ctx, entity, body=body)
	if entity not in spec.exposed_entities() or entity in spec.no_edit():
		raise GrocyError('Entity does not exist or is not exposed')
	if entity in spec.edit_requires_admin():
		ctx.require('ADMIN')
	_clean_userfield(entity, body)
	with ctx.db.transaction():
		if entity == 'product_barcodes':
			_gs1_to_gtin(body)
			_check_store_label(ctx, body)
		if entity == 'userfields':
			field_log.check_type(body)
		new_id = ctx.db.insert(entity, body)
		if entity == 'products':
			product_review.record(ctx, new_id)  # Recently added says who made it
		_auto_add_missing(ctx, entity)
		if entity == 'userobjects':
			# An entity with a code prefix numbers its new items
			item_codes.assign_if_numbered(ctx.db, new_id)
		if entity == 'userentities':
			# Only admins see a new custom entity until an admin gives others access
			others = [u['id'] for u in ctx.db.query('SELECT id FROM users') if not ctx.users.is_admin(u['id'])]
			module_access.hide_new_entity(ctx.db, new_id, others)
	return {'created_object_id': new_id}


@router.put('/objects/{entity}/{object_id}', status_code=204)
def edit_object(entity: str, object_id: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	_edit_permission(ctx, entity, object_id=object_id)
	if entity == 'userobjects' and 'userentity_id' in body:
		# Moving an item to another custom entity needs Edit there too
		_edit_permission(ctx, entity, body=body)
	if entity not in spec.exposed_entities() or entity in spec.no_edit():
		raise GrocyError('Entity does not exist or is not exposed')
	if entity in spec.edit_requires_admin():
		ctx.require('ADMIN')
	_clean_userfield(entity, body)
	with ctx.db.transaction():
		current = ctx.db.get(entity, object_id)
		if current is None:
			raise GrocyError('Object not found')
		if entity == 'userentities':
			item_codes.check_prefix_change(ctx.db, current, body)
		if entity == 'product_barcodes':
			_gs1_to_gtin(body)
			_check_store_label(ctx, {**current, **body})
		if entity == 'meal_plan':
			body.pop('basil_school', None)
			school_menus.check_edit(ctx.db, current, body)  # a school meal stays on its day
		if entity == 'userfields':
			field_log.check_type(body, current)
		ctx.db.update(entity, object_id, body)
		_auto_add_missing(ctx, entity)
		if entity == 'userfields' and 'type' in body:
			people_field.convert(ctx.db, object_id, current.get('type'), body['type'])  # names become people and back
		if entity == 'userfields' and body.get('log'):
			field_log.seed(ctx.db, ctx.db.get('userfields', object_id))  # a number made a log keeps what it held
	return Response(status_code=204)


@router.delete('/objects/{entity}/{object_id}', status_code=204)
def delete_object(entity: str, object_id: str, ctx: Ctx = Depends(get_ctx)):
	_edit_permission(ctx, entity, deleting=True, object_id=object_id)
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
		if entity == 'meal_plan':
			school_menus.hide(ctx.db, row['id'])  # a deleted school meal is hidden for its day
		if entity == 'products':
			# A leftover eaten and gone: the meals it was planned for keep its picture
			leftover_pictures.keep_for_planned_meals(ctx.db, FilesService(ctx.config.storage_path), row)
		if entity == 'userobjects':
			e = ctx.db.get('userentities', row.get('userentity_id'))
			if e:
				field_log.forget_item(ctx.db, e['name'], row['id'])
		if entity == 'userfields':
			field_log.forget_field(ctx.db, row['id'])
		ctx.db.execute(f'DELETE FROM {quote_ident(entity)} WHERE id = ?', [object_id])
	return Response(status_code=204)


@router.get('/userfields/{entity}/{object_id}')
def get_userfields(entity: str, object_id: str, ctx: Ctx = Depends(get_ctx)):
	module = _entity_of_userfields(ctx, entity)
	if module and module.startswith('entity:'):
		ctx.require_module(module, 'view')
	elif entity in module_access.ENTITIES:
		_read_permission(ctx, entity)
	return userfields.get_values(ctx.db, entity, object_id)


def _mine_userfields(ctx: Ctx, module: str, object_id, body: dict):
	"""Mine on a custom entity (services/module_access.py): the item must name the caller, and who its people
	fields name stays as it is. Sending them unchanged is fine: the apps save every field at once."""
	row = ctx.db.get('userobjects', object_id)
	if row is None or module_access.entity_module(row.get('userentity_id')) != module:
		raise GrocyError("You can only change your own items here: ones that name you", 403)
	ctx.users.require_item(row)
	for f in module_access.people_fields(ctx.db, row['userentity_id']):
		if f['name'] not in body:
			continue
		now_ = ctx.db.one('SELECT value FROM userfield_values WHERE field_id = ? AND object_id = ?', [f['id'], str(object_id)])
		before = set(people_field.ids_of(now_['value'] if now_ else None))
		after = set(people_field.ids_of(people_field.clean(ctx.db, body[f['name']])))
		if before != after:
			raise GrocyError('Only someone who can edit this list changes who an item names', 403)


@router.put('/userfields/{entity}/{object_id}', status_code=204)
def set_userfields(entity: str, object_id: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	# A custom field's value is part of the thing it's on: Edit on that module
	module = _entity_of_userfields(ctx, entity)
	if module and module.startswith('entity:') and ctx.users.module_level(module) == 'mine':
		_mine_userfields(ctx, module, object_id, body)
	elif module:
		ctx.require_module(module, 'edit')
	else:
		ctx.require('MASTER_DATA_EDIT')
	with ctx.db.transaction():
		userfields.set_values(ctx.db, entity, object_id, body)
	return Response(status_code=204)
