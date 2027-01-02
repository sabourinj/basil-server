"""/stock/... Port of grocy's StockApiController."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response

from ..context import Ctx
from ..deps import get_ctx, json_body
from ..errors import GrocyError
from ..query import filtered, query_list
from ..services import barcode_lookup, gs1, labels
from ..services.common import empty, filter_bool, is_iso_date, is_numeric, php_bool, today
from ..services.files import FilesService
from ..services.stock import TRANSACTION_TYPE_CONSUME, TRANSACTION_TYPE_PURCHASE, StockService

router = APIRouter()

REQUIRE_BODY = 'Request body could not be parsed (probably invalid JSON format or missing/wrong Content-Type header)'


def _num_or_none(body: dict, key: str, allow_empty=True):
	v = body.get(key)
	if v is None or (not allow_empty and empty(v)):
		return None
	return v if is_numeric(v) else None


def _list_id(body: dict):
	v = body.get('list_id')
	return int(float(v)) if not empty(v) and is_numeric(v) else 1


def _transactions(ctx: Ctx, transaction_id: str):
	rows = ctx.db.query('SELECT * FROM stock_log WHERE transaction_id = ?', [transaction_id])
	if not rows:
		raise GrocyError('No transaction was found by the given transaction id')
	return rows


def _with_grocycode_entry(svc: StockService, barcode: str, body: dict) -> tuple[int, dict]:
	product_id = svc.product_id_from_barcode(barcode)
	gc = labels.parse_grocycode(barcode)
	if gc and gc[2]:
		body = {**body, 'stock_entry_id': gc[2][0]}
	return product_id, body


# ---------------------------------------------------------------------- current stock

@router.get('/stock')
def current_stock(ctx: Ctx = Depends(get_ctx)):
	return StockService(ctx).current_stock()


@router.get('/stock/volatile')
def volatile_stock(request: Request, ctx: Ctx = Depends(get_ctx)):
	days = request.query_params.get('due_soon_days')
	days = int(float(days)) if days and is_numeric(days) and not empty(days) else 5
	svc = StockService(ctx)
	return {
		'due_products': svc.due_products(days, True, 1),
		'overdue_products': svc.due_products(-1, False, 1),
		'expired_products': svc.due_products(-1, False, 2),
		'missing_products': svc.missing_products(),
	}


# ---------------------------------------------------------------------- entries

@router.get('/stock/entry/{entry_id}')
def stock_entry(entry_id: int, ctx: Ctx = Depends(get_ctx)):
	return ctx.db.get('stock', entry_id)


@router.put('/stock/entry/{entry_id}')
def edit_stock_entry(entry_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('STOCK_EDIT')
	if 'amount' not in body:
		raise GrocyError('An amount is required')
	bbd = body.get('best_before_date') if is_iso_date(body.get('best_before_date')) else None
	with ctx.db.transaction():
		tid = StockService(ctx).edit_stock_entry(entry_id, body['amount'], bbd, _num_or_none(body, 'location_id'),
			_num_or_none(body, 'shopping_location_id'), _num_or_none(body, 'price'), body.get('open'),
			body.get('purchased_date'), body.get('note'))
	return _transactions(ctx, tid)


@router.get('/stock/entry/{entry_id}/printlabel')
def stock_entry_print_label(entry_id: int, ctx: Ctx = Depends(get_ctx)):
	entry = ctx.db.get('stock', entry_id)
	if entry is None:
		raise GrocyError('Stock entry does not exist')
	details = StockService(ctx).product_details(entry['product_id'])
	data = labels.label_data(ctx.config, {
		'product': details['product']['name'],
		'grocycode': labels.grocycode('p', entry['product_id'], [entry['stock_id']]),
		'details': details,
		'stock_entry': entry,
	})
	if ctx.config['FEATURE_FLAG_STOCK_BEST_BEFORE_DATE_TRACKING']:
		data['due_date'] = f"DD: {entry['best_before_date']}"
	labels.print_now(ctx.config, data)
	return data


@router.get('/stock/locations/{location_id}/entries')
def location_entries(location_id: int, request: Request, ctx: Ctx = Depends(get_ctx)):
	if not StockService(ctx).location_exists(location_id):
		raise GrocyError('Location does not exist')
	return filtered(ctx.db, 'stock', query_list(request.query_params), 'location_id = ?', [location_id])


# ---------------------------------------------------------------------- by barcode (before /{product_id})

@router.get('/stock/products/by-barcode/{barcode:path}')
def product_details_by_barcode(barcode: str, ctx: Ctx = Depends(get_ctx)):
	svc = StockService(ctx)
	return svc.product_details(svc.product_id_from_barcode(barcode))


@router.post('/stock/products/by-barcode/{barcode:path}/add')
def add_by_barcode(barcode: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	return _add(StockService(ctx).product_id_from_barcode(barcode), body, ctx)


@router.post('/stock/products/by-barcode/{barcode:path}/consume')
def consume_by_barcode(barcode: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	product_id, body = _with_grocycode_entry(StockService(ctx), barcode, body)
	return _consume(product_id, body, ctx)


@router.post('/stock/products/by-barcode/{barcode:path}/transfer')
def transfer_by_barcode(barcode: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	product_id, body = _with_grocycode_entry(StockService(ctx), barcode, body)
	return _transfer(product_id, body, ctx)


@router.post('/stock/products/by-barcode/{barcode:path}/inventory')
def inventory_by_barcode(barcode: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	return _inventory(StockService(ctx).product_id_from_barcode(barcode), body, ctx)


@router.post('/stock/products/by-barcode/{barcode:path}/open')
def open_by_barcode(barcode: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	product_id, body = _with_grocycode_entry(StockService(ctx), barcode, body)
	return _open(product_id, body, ctx)


# ---------------------------------------------------------------------- products

@router.get('/stock/products/{product_id}')
def product_details(product_id: int, ctx: Ctx = Depends(get_ctx)):
	return StockService(ctx).product_details(product_id)


@router.get('/stock/products/{product_id}/entries')
def product_entries(product_id: int, request: Request, ctx: Ctx = Depends(get_ctx)):
	sub = filter_bool(request.query_params.get('include_sub_products', False))
	where, args = StockService(ctx).stock_entries_where(product_id, None, False, sub)
	return filtered(ctx.db, 'stock_next_use', query_list(request.query_params), where, args)


@router.get('/stock/products/{product_id}/locations')
def product_locations(product_id: int, request: Request, ctx: Ctx = Depends(get_ctx)):
	sub = filter_bool(request.query_params.get('include_sub_products', False))
	where, args = StockService(ctx).stock_locations_where(product_id, sub)
	return filtered(ctx.db, 'stock_current_locations', query_list(request.query_params), where, args)


@router.get('/stock/products/{product_id}/price-history')
def price_history(product_id: int, ctx: Ctx = Depends(get_ctx)):
	return StockService(ctx).price_history(product_id)


@router.get('/stock/products/{product_id}/printlabel')
def product_print_label(product_id: int, ctx: Ctx = Depends(get_ctx)):
	details = StockService(ctx).product_details(product_id)
	data = labels.label_data(ctx.config, {
		'product': details['product']['name'],
		'grocycode': labels.grocycode('p', product_id),
		'details': details,
	})
	labels.print_now(ctx.config, data)
	return data


def _add(product_id: int, body: dict, ctx: Ctx):
	ctx.require('STOCK_PURCHASE')
	if 'amount' not in body:
		raise GrocyError('An amount is required')
	bbd = body['best_before_date'] if is_iso_date(body.get('best_before_date')) else None
	purchased = body['purchased_date'] if is_iso_date(body.get('purchased_date')) else today()
	ttype = body.get('transaction_type') or TRANSACTION_TYPE_PURCHASE
	label = body.get('stock_label_type') if is_numeric(body.get('stock_label_type')) else 0
	with ctx.db.transaction():
		tid = StockService(ctx).add_product(product_id, body['amount'], bbd, ttype, purchased, _num_or_none(body, 'price'),
			_num_or_none(body, 'location_id'), _num_or_none(body, 'shopping_location_id'), None, label, False, body.get('note'))
	return _transactions(ctx, tid)


@router.post('/stock/products/{product_id}/add')
def add_product(product_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	return _add(product_id, body, ctx)


def _consume(product_id: int, body: dict, ctx: Ctx):
	ctx.require('STOCK_CONSUME')
	if 'amount' not in body:
		raise GrocyError('An amount is required')
	ttype = TRANSACTION_TYPE_CONSUME
	# grocy checks 'transaction_type' but reads 'transactiontype'; accept either
	if not empty(body.get('transactiontype')):
		ttype = body['transactiontype']
	elif not empty(body.get('transaction_type')):
		ttype = body['transaction_type']
	entry = body.get('stock_entry_id') if not empty(body.get('stock_entry_id')) else 'default'
	recipe_id = body.get('recipe_id') if is_numeric(body.get('recipe_id')) else None
	with ctx.db.transaction():
		tid = StockService(ctx).consume_product(product_id, body['amount'], body.get('spoiled', False), ttype, entry,
			recipe_id, _num_or_none(body, 'location_id', allow_empty=False), None,
			php_bool(body.get('allow_subproduct_substitution', False)), php_bool(body.get('exact_amount', False)))
		# A leftover eaten (not thrown out): the meal it was planned for is done
		if ttype == TRANSACTION_TYPE_CONSUME and not php_bool(body.get('spoiled', False)):
			StockService(ctx).planned_leftover_eaten(product_id, tid)
	return _transactions(ctx, tid)


@router.post('/stock/products/{product_id}/consume')
def consume_product(product_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	return _consume(product_id, body, ctx)


def _transfer(product_id: int, body: dict, ctx: Ctx):
	ctx.require('STOCK_TRANSFER')
	if 'amount' not in body:
		raise GrocyError('An amount is required')
	if 'location_id_from' not in body:
		raise GrocyError('A transfer from location is required')
	if 'location_id_to' not in body:
		raise GrocyError('A transfer to location is required')
	entry = body.get('stock_entry_id') if not empty(body.get('stock_entry_id')) else 'default'
	with ctx.db.transaction():
		tid = StockService(ctx).transfer_product(product_id, body['amount'], int(body['location_id_from']),
			int(body['location_id_to']), entry)
	return _transactions(ctx, tid)


@router.post('/stock/products/{product_id}/transfer')
def transfer_product(product_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	return _transfer(product_id, body, ctx)


def _inventory(product_id: int, body: dict, ctx: Ctx):
	ctx.require('STOCK_INVENTORY')
	if 'new_amount' not in body:
		raise GrocyError('An new amount is required')
	bbd = body['best_before_date'] if is_iso_date(body.get('best_before_date')) else None
	purchased = body['purchased_date'] if is_iso_date(body.get('purchased_date')) else None
	label = body.get('stock_label_type') if is_numeric(body.get('stock_label_type')) else 0
	with ctx.db.transaction():
		tid = StockService(ctx).inventory_product(product_id, body['new_amount'], bbd, _num_or_none(body, 'location_id'),
			_num_or_none(body, 'price'), _num_or_none(body, 'shopping_location_id'), purchased, label, body.get('note'))
	return _transactions(ctx, tid)


@router.post('/stock/products/{product_id}/inventory')
def inventory_product(product_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	return _inventory(product_id, body, ctx)


def _open(product_id: int, body: dict, ctx: Ctx):
	ctx.require('STOCK_OPEN')
	if 'amount' not in body:
		raise GrocyError('An amount is required')
	entry = body.get('stock_entry_id') if not empty(body.get('stock_entry_id')) else 'default'
	with ctx.db.transaction():
		tid = StockService(ctx).open_product(product_id, body['amount'], _num_or_none(body, 'location_id', allow_empty=False),
			entry, None, php_bool(body.get('allow_subproduct_substitution', False)))
	return _transactions(ctx, tid)


@router.post('/stock/products/{product_id}/open')
def open_product(product_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	return _open(product_id, body, ctx)


@router.post('/stock/products/{keep_id}/merge/{remove_id}', status_code=204)
def merge_products(keep_id: int, remove_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('STOCK_EDIT')
	StockService(ctx).merge_products(keep_id, remove_id)
	return Response(status_code=204)


@router.post('/stock/products/{product_id}/copy')
def copy_product(product_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('STOCK_EDIT')
	with ctx.db.transaction():
		new_id = StockService(ctx).copy_product(product_id)
	return {'created_object_id': new_id}


# ---------------------------------------------------------------------- bookings / transactions

@router.get('/stock/bookings/{booking_id}')
def stock_booking(booking_id: int, ctx: Ctx = Depends(get_ctx)):
	row = ctx.db.get('stock_log', booking_id)
	if row is None:
		raise GrocyError('Stock booking does not exist')
	return row


@router.post('/stock/bookings/{booking_id}/undo', status_code=204)
def undo_booking(booking_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('STOCK_EDIT')
	with ctx.db.transaction():
		StockService(ctx).undo_booking(booking_id)
	return Response(status_code=204)


@router.get('/stock/transactions/{transaction_id}')
def stock_transactions(transaction_id: str, ctx: Ctx = Depends(get_ctx)):
	return _transactions(ctx, transaction_id)


@router.post('/stock/transactions/{transaction_id}/undo', status_code=204)
def undo_transaction(transaction_id: str, ctx: Ctx = Depends(get_ctx)):
	ctx.require('STOCK_EDIT')
	with ctx.db.transaction():
		StockService(ctx).undo_transaction(transaction_id)
	return Response(status_code=204)


# ---------------------------------------------------------------------- external barcode lookup

@router.get('/stock/barcodes/external-lookup/{barcode:path}')
def external_lookup(barcode: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	# Looking up a barcode is for adding a product from it: Edit on Stock
	ctx.require_module('stock', 'edit')
	add = request.query_params.get('add') in ('true', '1')
	# A GS1 QR or Data Matrix code: the catalog is asked about its GTIN, and the product is saved with it
	output = barcode_lookup.lookup(ctx, gs1.gtin_of(barcode) or barcode)
	if output is None or not add:
		return output
	image = barcode_lookup.fetch_image(output['__image_url'], ctx.config.off_user_agent) if output.get('__image_url') else None
	with ctx.db.transaction():
		return barcode_lookup.save_found_product(ctx, output, image, FilesService(ctx.config.storage_path))


# ---------------------------------------------------------------------- shopping list

@router.post('/stock/shoppinglist/add-missing-products', status_code=204)
def add_missing(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_ADD')
	with ctx.db.transaction():
		StockService(ctx).add_missing_products_to_shopping_list(_list_id(body))
	return Response(status_code=204)


@router.post('/stock/shoppinglist/add-overdue-products', status_code=204)
def add_overdue(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_ADD')
	with ctx.db.transaction():
		StockService(ctx).add_overdue_products_to_shopping_list(_list_id(body))
	return Response(status_code=204)


@router.post('/stock/shoppinglist/add-expired-products', status_code=204)
def add_expired(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_ADD')
	with ctx.db.transaction():
		StockService(ctx).add_expired_products_to_shopping_list(_list_id(body))
	return Response(status_code=204)


@router.post('/stock/shoppinglist/copy')
def copy_list(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_ADD')
	if empty(body.get('list_id')) or not is_numeric(body.get('list_id')):
		raise GrocyError('No valid list_id was supplied')
	with ctx.db.transaction():
		new_id = StockService(ctx).copy_shopping_list(int(float(body['list_id'])))
	return {'created_object_id': new_id}


@router.post('/stock/shoppinglist/clear', status_code=204)
def clear_list(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_DELETE')
	done_only = 'done_only' in body and filter_bool(body['done_only'])
	with ctx.db.transaction():
		StockService(ctx).clear_shopping_list(_list_id(body), done_only)
	return Response(status_code=204)


@router.post('/stock/shoppinglist/add-product', status_code=204)
def add_to_list(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_ADD')
	amount = body['product_amount'] if not empty(body.get('product_amount')) and is_numeric(body.get('product_amount')) else 1
	product_id = body['product_id'] if not empty(body.get('product_id')) and is_numeric(body.get('product_id')) else None
	note = body['note'] if not empty(body.get('note')) else None
	qu_id = body['qu_id'] if not empty(body.get('qu_id')) else -1
	if product_id is None:
		raise GrocyError('No product id was supplied')
	with ctx.db.transaction():
		StockService(ctx).add_product_to_shopping_list(int(float(product_id)), amount, qu_id, note, _list_id(body))
	return Response(status_code=204)


@router.post('/stock/shoppinglist/remove-product', status_code=204)
def remove_from_list(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('SHOPPINGLIST_ITEMS_DELETE')
	amount = body['product_amount'] if not empty(body.get('product_amount')) and is_numeric(body.get('product_amount')) else 1
	product_id = body['product_id'] if not empty(body.get('product_id')) and is_numeric(body.get('product_id')) else None
	if product_id is None:
		raise GrocyError('No product id was supplied')
	with ctx.db.transaction():
		StockService(ctx).remove_product_from_shopping_list(int(float(product_id)), amount, _list_id(body))
	return Response(status_code=204)
