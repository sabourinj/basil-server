"""basil-server's own API for Basil's apps, apart from grocy's. A client finds out what's here from
`server.features` in /api/system/info (grocy has no `server` object) and hides what isn't listed.

	GET  /api/basil/gemini/v1beta/models?pageSize=...            Gemini's model list, with the server's key
	POST /api/basil/gemini/v1beta/models/{model}:generateContent  a Gemini request, with the server's key
	                                                              (feature "gemini"; see services/gemini.py)
	GET  /api/basil/barcode-lookup/{barcode}                      what Open Food Facts, Open Products Facts or
	                                                              UPCitemdb know about a barcode
	                                                              (feature "barcode_lookup": any catalog on; see services/catalogs.py)
	GET  /api/basil/attributions                                  {"attributions": [{"id", "what", "who", "license", "url"}]}:
	                                                              the outside sources in use, to credit (feature
	                                                              "attributions"; see services/attributions.py)
	GET  /api/basil/lookup                                        {"sources": [{"id", "name", "code", "hint", "attributes":
	                                                              [{"id", "name", "type"}]}]}: the public databases a
	                                                              custom field can look its code up in (feature "field_lookup")
	GET  /api/basil/lookup/{source}/{code}                        {"source", "code", "found_in", "values": {attribute: text}}
	                                                              (see services/field_lookup.py)
	GET  /api/basil/items/by-code/{code}                          {"entity": {"id", "name", "caption"}, "object": the item,
	                                                              with "userfields" and "basil_code"}: the custom entity
	                                                              item whose label holds this code (feature "item_labels")
	PUT  /api/basil/items/{object_id}/code                        {"code": "..."} gives an item that code (a pre-printed
	                                                              sticker's); {} or {"code": ""} its entity's next number;
	                                                              {"code": null} takes its code away. -> {"code"}
	GET  /api/basil/items/{object_id}/printlabel                  prints the item's label (numbering it first if it
	                                                              has no code), like grocy's printlabel routes; returns
	                                                              what was sent (see services/item_codes.py)
	POST /api/basil/devices/pair                                  {"code", "kind", "name", "hostname", "hardware_id",
	                                                              "version"}, no key: pair a device ("capture", the
	                                                              default, or "bulk") with a code from the admin page;
	                                                              returns its API key and config (feature "device_pairing")
	GET  /api/basil/bulk                                          {"items": [{"id", "name", "amount", "min_stock_amount", "unit",
	                                                              "unit_plural"}]}: the active products marked Bulk, by name,
	                                                              with their stock, for Basil Bulk (feature "bulk_items";
	                                                              see services/bulk.py). Needs View on stock
	GET  /api/basil/devices/me/config                             the calling device's settings and MQTT broker
	POST /api/basil/devices/me/heartbeat                          {"version", "scanner_connected", "queue_depth",
	                                                              "last_scan", "last_result", "uptime_sec", "item_count",
	                                                              "sync_age_sec", "admin_url"} -> config_version; the
	                                                              admin page links to admin_url, or else to port 8088 at the hostname it paired with
	(see services/devices.py)
	GET  /api/basil/me                                            {"scan_only", "ai_allowed"}: what an admin set for
	                                                              the caller that the apps follow (feature "user_options")
	GET  /api/basil/me/modules[?mine=1]                           the caller's level for each module, "none",
	                                                              "view", "edit" or "manage" (and "mine", on Chores
	                                                              and custom entities, only with ?mine=1: feature
	                                                              "access_mine"; "view" without), with the server's
	                                                              feature flags applied: {"stock": "edit",
	                                                              "entity:3": "none", ...} (feature "module_access";
	                                                              see services/module_access.py)
	PUT  /api/basil/me/key                                        {"name"}, with the key in GROCY-API-KEY: a phone
	                                                              names the key it signed in with ("Pixel 8"), when
	                                                              the key has no name of its own yet: none, or Basil
	                                                              Web's Connect a phone's. -> {"renamed", "description"}
	                                                              (feature "key_names")
	GET  /api/basil/me/nav                                        {"items": ["scan", "stock", ...]}: the caller's menu
	                                                              order, [] for the default (feature "nav_order")
	PUT  /api/basil/me/nav                                        {"items": [...]}: saves it; [] goes back to the
	                                                              default (see services/preferences.py)
	GET  /api/basil/me/start                                      {"screen": "stock"}: the menu item the caller's
	                                                              apps open to, null for each app's default
	                                                              (feature "start_screen")
	PUT  /api/basil/me/start                                      {"screen": "entity/3"}: saves it; null goes back
	                                                              to the default
	GET  /api/basil/me/views                                      {"stock_sort", "stock_view", "chores_view", "chores_mine", "plan_days", "entities": {"3": "list"}}:
	                                                              how the caller's lists are shown, null for the
	                                                              apps' defaults (feature "view_prefs")
	PUT  /api/basil/me/views                                      any of those keys; one left out stays, null resets
	GET  /api/basil/school-meals/hidden?from=&to=                 {"meals": [{"day", "section_id", "note"}]}: the school
	                                                              meals a person hid (deleted) from those days, today on
	                                                              by default (feature "school_meals"); a school meal's
	                                                              meal_plan row has "basil_school": true and can't move
	                                                              to another day or meal (409)
	POST /api/basil/school-meals/show                             {"day", "section_id"}: puts a hidden one back ->
	                                                              {"created_object_id"} (see services/school_menus.py)
	PUT  /api/basil/school-meals/{entry_id}/kids                  {"kids": [<user id>]}: who's having a school meal, of
	                                                              its school's users -> {"kids": [{"id", "name", "on"}]};
	                                                              a meal_plan row lists them as "basil_school_kids"
	GET  /api/basil/field-log/{entity_id}?object_id=&since=        a custom entity's log fields, its people, their
	                                                              entries, newest first, and "me", the caller's user
	                                                              id (feature "field_log")
	POST /api/basil/field-log                                     {"field_id", "object_id", "user_id", "amount", "at",
	                                                              "note"}: log an entry; amount defaults to the field's
	                                                              step, user_id to the caller -> {"entry", "total"}
	DELETE /api/basil/field-log/{entry_id}                        -> {"object_id", "total"} (see services/field_log.py).
	                                                              Without manage on the list, only your own entries
	                                                              ("manage" in the GET says which)
	GET  /api/basil/userfields/{field_id}/as-people              {"kept", "unmatched": ["..."]}: what changing the field
	                                                              into a people field (type "user", feature
	                                                              "user_fields") would keep (see services/people_field.py)
	GET  /api/basil/dashboard?days=30&to=                         figures over the last days (to today, or to), each beside
	                                                              the period just before: stock, if the caller can view
	                                                              it, and each custom entity shown on the dashboard
	                                                              (userentities.show_on_dashboard) they can view. Needs
	                                                              View on the dashboards module
	                                                              (feature "dashboards"; see services/dashboard.py)
	GET  /api/basil/dashboard/insights?section=&days=30&to=&refresh=  {"section", "insights": [{"tone", "text"}], ...}:
	                                                              Gemini's few sentences about one section's figures,
	                                                              with the server's key; kept for a few hours unless
	                                                              refresh=1 (feature "dashboard_insights"; see
	                                                              services/dashboard_insights.py)
	GET  /api/basil/recipes/{id}/steps                            {"steps": ["..."], "saved"}: a recipe's instructions as
	                                                              steps, for cooking mode (feature "recipe_steps")
	PUT  /api/basil/recipes/{id}/steps                            {"steps": ["..."]}: saves them, and the recipe's
	                                                              description as a numbered list (see services/recipe_steps.py)
	POST /api/basil/recipes                                       {"name", "servings", "steps", "ingredients": [{"name",
	                                                              "amount", "unit", "stock_item", "from", "note"}]}: a new
	                                                              recipe from a meal idea, its ingredients matched to
	                                                              products, a brand's through its generic product;
	                                                              "create_products": false makes none and keeps the rest
	                                                              as text-only -> {"created_object_id", "ingredients"}
	GET  /api/basil/recipes/{id}/text-ingredients                 {"ingredients": [{"name", "amount_text", "note"}]}: the
	                                                              recipe's ingredients linked to no product (feature
	                                                              "recipe_text_ingredients"); PUT saves the list
	                                                              (see services/recipe_text_ingredients.py)
	POST /api/basil/recipes/{id}/picture-from-pdf[?page=N]        the PDF as the body: the largest photo embedded in it (or
	                                                              in page N) becomes the recipe's picture -> {"picture_file_name"}
	                                                              (feature "recipe_pdf_picture"; see services/pdf_pictures.py)
	GET  /api/basil/products/recent                               {"count", "items": [{"id", "name", "brand", "product_group_id",
	                                                              "location_id", "picture_file_name", "active", "created",
	                                                              "created_by", "created_by_name", "created_via"}]}: Recently
	                                                              added, the products made since they were last looked over,
	                                                              newest first (feature "product_review"; migration 9034,
	                                                              services/product_review.py). Needs Manage on stock
	GET  /api/basil/products/recent/count                         {"count"}: how many are waiting, for the menu
	POST /api/basil/products/recent/reviewed                      {"product_ids": [...]} or {"all": true} -> {"reviewed",
	                                                              "count"}: takes them off the list, for everyone
	GET  /api/basil/activity?sources=&before=&limit=&user=&via=&q= {"sources", "items": [{"id", "source", "at", "text", "detail",
	                                                              "user_id", "user_name", "via", "undone", ...}], "next",
	                                                              "waiting", "people", "devices"}: what's happened across the household, newest
	                                                              first (feature "activity"; services/activity.py). Each
	                                                              module's to those who manage it, everything to admins
	POST /api/basil/chores/executions/delete                      {"execution_ids": [...]} -> {"deleted"}: removes chore
	                                                              executions from the log for good, where grocy can only
	                                                              undo them (feature "chore_log_delete"). Needs Manage on chores
	GET  /api/basil/recipes/requests                              {"requests": [{"recipe_id", "count", "mine", "by"}]}: recipes
	                                                              people asked for, most wanted first (feature "recipe_requests")
	PUT  /api/basil/recipes/{id}/request                          asks for it, once each; DELETE takes one's own back. They
	                                                              clear when it's marked done on the meal plan (migration 9032)
	GET  /api/basil/recipes/amount-checks?recipe_id=              {"checks": [...]}: ingredient amounts that look like the
	                                                              wrong unit (2 eggs stored as 2 packs), a recipe's or
	                                                              every recipe's (feature "recipe_amount_checks"; see
	                                                              services/recipe_amounts.py)
	POST /api/basil/recipes/amount-checks/{recipe_pos_id}         {"action": "fix" | "keep"} -> that recipe's checks
	GET  /api/basil/recipes/{id}/share                            {"shared", "token", "path", "url"}: the recipe's public
	                                                              link, if it has one (feature "recipe_share"; migration
	                                                              9043, services/recipe_shares.py)
	PUT  /api/basil/recipes/{id}/share                            shares it: the same link every time; DELETE stops
	                                                              sharing, and the link stops working. Needs Edit on recipes
	GET  /api/basil/shared/{token}                                no key: a shared recipe's card (name, servings,
	                                                              ingredients, steps), for the page at /share/{token}
	GET  /api/basil/shared/{token}/picture?size=                  no key: its picture
	GET  /api/basil/off/products/{id}                             {"product_id", "name", "server", "prefill", "offer", "barcodes":
	                                                              [{"barcode", "known", "off", "missing_fields", "missing_images",
	                                                              "would_fill", "contributions", "declined", "offer"}]}: what Open
	                                                              Food Facts has for the product and what Basil would fill
	                                                              (feature "off_contribute": the admin set up an OFF account;
	                                                              migration 9044, services/off_contribute.py). Needs Manage on stock
	POST /api/basil/off/products/{id}                             {"barcode", "product_name", "brands", "quantity", "lang",
	                                                              "photos": {"front", "ingredients", "nutrition"}, "confirmed": true}:
	                                                              sends OFF what it lacks, a front photo required -> {"status", ...}
	POST /api/basil/off/products/{id}/decline                     {"barcode"?}: Not this one -> {"barcodes"}
"""

from __future__ import annotations

import logging
import re

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from ..apidoc import (Attributions, TextIngredients, RecipePicture, BarcodeHit, BulkItems, ConfigVersion, Dashboard, DashboardInsights, DeviceConfig, FieldLog, FieldLogAdd, FieldLogAdded, FieldLogRemoved, Heartbeat, HiddenSchoolMeals, ItemByCode, ItemCode, ItemCodeSet,
	KeyName, KeyRenamed, LabelData, LookupResult, LookupSources, MeOptions, Modules, Nav, Paired, PairRequest, PeoplePreview, RecipeFromIdea,
	AmountCheckAction, AmountChecks, OffDecline, OffDeclined, OffPreview, OffSend, OffSent,
	ProductsReviewed, ProductsReviewedResult, RecentCount, RecentProducts, Activity, ChoreExecutionsDelete, ChoreExecutionsDeleted,
	RecipeMade, RecipeRequest, RecipeRequests, RecipeShare, RecipeSteps, RecipeStepsChange, SchoolMealKids, SharedRecipe,
	SchoolMealKidsChange, SchoolMealShow, SchoolMealShown, Start, Views, doc, query)
from ..context import Ctx
from ..db import Database
from ..deps import API_KEY_HEADER, get_ctx, json_body
from ..errors import GrocyError
from ..services.chores import ChoresService
from ..services.files import FilesService, content_type
from ..services import (activity, apikeys, attributions, bulk, catalogs, dashboard, dashboard_insights, devices, field_log, field_lookup, gemini, gs1, item_codes, labels, module_access, off_contribute, people_field, preferences, product_review, recipe_amounts, recipe_requests, recipe_shares, recipe_text_ingredients, pdf_pictures, recipe_steps,
	school_menus, userfields, variable_measure)

log = logging.getLogger('basil_server')

router = APIRouter(prefix='/basil')

MAX_BODY = 20 * 1024 * 1024  # a few photos, base64-encoded


async def raw_body(request: Request) -> bytes:
	return await request.body()


def _error(status: int, message: str) -> JSONResponse:
	return JSONResponse({'error_message': message}, status)


@router.post('/devices/pair', **doc(Paired, body=PairRequest, tag='Devices', summary='Pair a device with a code from the admin page', errors=(400, 403, 429), no_auth=True))
def pair_device(request: Request, body: dict = Depends(json_body)):
	# No key: the pairing code is what lets the device in
	config = request.app.state.config
	kind = devices.kind_of(body)  # before the code is used up, so a wrong kind doesn't waste it
	pending = devices.take_code(body.get('code'), request.client.host if request.client else '')
	db = Database(config.db_path)
	try:
		with db.transaction():
			device, key = devices.pair(db, pending, body, kind)
		return {'api_key': key, **devices.config_for(config, db, device)}
	finally:
		db.close()


def _this_device(request: Request, ctx: Ctx) -> dict:
	device = devices.device_for_key(ctx.db, request.headers.get(API_KEY_HEADER) or request.query_params.get(API_KEY_HEADER))
	if device is None:
		raise GrocyError("This API key doesn't belong to a paired device", 404)
	return device


@router.get('/bulk', **doc(BulkItems, tag='Devices', summary='The products marked Bulk, with their stock, for Basil Bulk', errors=(401, 403)))
def bulk_items(ctx: Ctx = Depends(get_ctx)):
	ctx.require_module('stock', 'view')
	return {'items': bulk.items(ctx.db)}


@router.get('/devices/me/config', **doc(DeviceConfig, tag='Devices', summary="The calling device's settings and MQTT broker", errors=(401, 404)))
def device_config(request: Request, ctx: Ctx = Depends(get_ctx)):
	return devices.config_for(ctx.config, ctx.db, _this_device(request, ctx))


@router.post('/devices/me/heartbeat', **doc(ConfigVersion, body=Heartbeat, tag='Devices', summary="A device's status", errors=(400, 401, 404)))
def device_heartbeat(request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	device = _this_device(request, ctx)
	with ctx.db.transaction():
		devices.heartbeat(ctx.db, device, body)
	return {'config_version': device['config_version']}


@router.get('/barcode-lookup/{barcode:path}', **doc(BarcodeHit, tag='Lookups', summary='What the public product catalogs know about a barcode', errors=(400, 401, 404, 502)))
def barcode_lookup(barcode: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	on = [p for p in catalogs.providers(ctx.config) if p['on']]
	if not on:
		return _error(404, 'Looking up unknown barcodes is off on this server. An admin can turn it on under Product '
			'lookup on the admin page.')
	code = barcode.strip()
	code = gs1.gtin_of(code) or code  # a GS1 QR or Data Matrix code: the catalogs are asked about its GTIN
	if not catalogs.valid_barcode(code):
		return _error(400, f'{code} is not a product barcode (6 to 14 digits)')
	if variable_measure.is_store_label(code):
		return _error(404, f"{code} is a store's own label (deli, meat or bakery counter), which no catalog knows.")
	# Tests point this at fake catalogs instead of the network
	hit, unreachable = catalogs.lookup(code, getattr(request.app.state, 'catalog_http_client', None),
		[p['id'] for p in on], ctx.config.off_user_agent)
	if hit:
		return hit
	if unreachable:
		log.warning('No barcode catalog could be reached')
		names = [p['name'] for p in on]
		return _error(502, "The server couldn't reach " + (' or '.join(names) if len(names) < 3
			else ', '.join(names[:-1]) + ' or ' + names[-1]) + '.')
	return _error(404, f'No catalog knows {code}.')


@router.get('/attributions', **doc(Attributions, tag='Lookups', summary='The outside sources in use, to credit', errors=(401,)))
def attributions_in_use(ctx: Ctx = Depends(get_ctx)):
	return {'attributions': attributions.in_use(ctx.db, ctx.config)}


@router.get('/lookup', **doc(LookupSources, tag='Lookups', summary='The public databases a custom field can look its code up in', errors=(401,)))
def lookup_sources(ctx: Ctx = Depends(get_ctx)):
	return {'sources': field_lookup.sources(ctx.config)}


@router.get('/lookup/{source}/{code:path}', **doc(LookupResult, tag='Lookups', summary='Look a code up in one of them', errors=(400, 401, 404, 502)))
def lookup_code(source: str, code: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	try:
		# Tests point this at fake databases instead of the network
		return field_lookup.lookup(source, code, ctx.config, getattr(request.app.state, 'catalog_http_client', None))
	except field_lookup.LookupError_ as ex:
		if ex.status == 502:
			log.warning('Field lookup: %s', ex)
		return _error(ex.status, str(ex))


def _item(ctx: Ctx, object_id, level: str) -> dict:
	row = ctx.db.get('userobjects', object_id)
	if row is None:
		raise GrocyError('Item not found', 404)
	if level == 'edit':
		ctx.users.require_item(row)  # Edit on its entity, or Mine and the item names the caller
	else:
		ctx.require_module(module_access.entity_module(row['userentity_id']), level)
	return row


@router.get('/items/by-code/{code:path}', **doc(ItemByCode, tag='Item labels', summary='The custom entity item whose label holds this code', errors=(401, 403, 404)))
def item_by_code(code: str, ctx: Ctx = Depends(get_ctx)):
	object_id = item_codes.find(ctx.db, code)
	if object_id is None:
		raise GrocyError(f'No item has the code {code}', 404)
	row = _item(ctx, object_id, 'view')
	userfields.attach_to_userobjects(ctx.db, [row])
	row['basil_code'] = item_codes.code_of(ctx.db, object_id)
	entity = ctx.db.get('userentities', row['userentity_id'])
	return {'entity': {k: entity.get(k) for k in ('id', 'name', 'caption')}, 'object': row}


@router.put('/items/{object_id}/code', **doc(ItemCodeSet, body=ItemCode, tag='Item labels', summary="Give an item a code, its entity's next number, or none", errors=(400, 401, 403, 404, 409)))
def set_item_code(object_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	_item(ctx, object_id, 'edit')
	with ctx.db.transaction():
		if 'code' in body and body['code'] is None:
			item_codes.remove(ctx.db, object_id)
			return {'code': None}
		code = str(body.get('code') or '').strip()
		if code:
			return {'code': item_codes.set_code(ctx.db, object_id, code)}
		return {'code': item_codes.assign_next(ctx.db, object_id)}


@router.get('/items/{object_id}/printlabel', **doc(LabelData, tag='Item labels', summary="Print an item's label, numbering it first if it has no code", errors=(400, 401, 403, 404)))
def print_item_label(object_id: int, ctx: Ctx = Depends(get_ctx)):
	code = item_codes.code_of(ctx.db, object_id)
	row = _item(ctx, object_id, 'view' if code else 'edit')
	if not (ctx.db.get('userentities', row['userentity_id']) or {}).get('print_labels', 1):
		raise GrocyError("This list doesn't print labels")  # its Print labels is off (migration 9027)
	if not code:
		with ctx.db.transaction():
			code = item_codes.assign_next(ctx.db, object_id)
	name, lines = item_codes.label(ctx.db, object_id)
	entity = ctx.db.get('userentities', row['userentity_id'])
	data = labels.label_data(ctx.config, {
		'product': name,
		'grocycode': code,
		'code_text': code,
		'lines': lines,
		'entity': entity.get('caption') or entity['name'],
	})
	labels.print_now(ctx.config, data)
	return data


@router.get('/gemini/{path:path}', operation_id='gemini_get', **doc(None, tag='Gemini', summary="Gemini's model list "
	'(v1beta/models), with the server\'s key: Google\'s API, passed on', errors=(), passthrough=True))
@router.post('/gemini/{path:path}', operation_id='gemini_post', **doc(None, tag='Gemini', summary='A Gemini request '
	'(v1beta/models/{model}:generateContent), with the server\'s key: Google\'s API, passed on', errors=(), passthrough=True))
def gemini_proxy(path: str, request: Request, body: bytes = Depends(raw_body), ctx: Ctx = Depends(get_ctx)):
	method = request.method
	if not gemini.allowed(method, path):
		return JSONResponse(gemini.error(404, f'{method} {path} is not passed on to Gemini', 'NOT_FOUND'), 404)
	key = ctx.config.gemini_api_key
	if not key:
		return JSONResponse(gemini.error(404, 'This server has no Gemini API key. An admin can add one on its '
			'admin page.', 'NOT_FOUND'), 404)
	if not gemini.user_allowed(ctx.db, ctx.user_id):
		return JSONResponse(gemini.error(403, "Your user isn't allowed to use this server's Gemini key. An admin "
			'can allow it on the admin page.', 'PERMISSION_DENIED'), 403)
	if len(body) > MAX_BODY:
		return JSONResponse(gemini.error(413, 'The request is too large.', 'INVALID_ARGUMENT'), 413)

	# Tests point this at a fake Google instead of the network
	client = getattr(request.app.state, 'gemini_http_client', None)
	try:
		res = gemini.forward(client, key, method, path, dict(request.query_params), body if method == 'POST' else None)
	except httpx.TimeoutException:
		return JSONResponse(gemini.error(504, 'Gemini took too long to answer.', 'DEADLINE_EXCEEDED'), 504)
	except httpx.HTTPError as ex:
		log.warning('Gemini could not be reached: %s', ex.__class__.__name__)
		return JSONResponse(gemini.error(502, "The server couldn't reach Gemini.", 'UNAVAILABLE'), 502)
	return Response(res.content, status_code=res.status_code,
		media_type=res.headers.get('content-type', 'application/json'))


@router.get('/me', **doc(MeOptions, tag='Me', summary='What an admin set for the caller', errors=(401,)))
def me(ctx: Ctx = Depends(get_ctx)):
	"""What an admin set for the caller that Basil's apps follow: scan_only shows Scan alone, and
	ai_allowed false turns Basil's AI off, the server's key and a key of their own alike."""
	row = ctx.db.one('SELECT scan_only, ai_allowed FROM users WHERE id = ?', [ctx.user_id]) or {}
	return {'scan_only': bool(row.get('scan_only')), 'ai_allowed': bool(row.get('ai_allowed', 1))}


@router.put('/me/key', **doc(KeyRenamed, body=KeyName, tag='Me', summary='Name the API key the caller signed in with', errors=(400, 401)))
def name_my_key(request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""A phone names the key it signed in with, so the admin page and Basil Web's settings can tell which
	key is which. A name someone typed is kept: only one Basil made (none, or Connect a phone's) is
	replaced."""
	if ctx.auth != 'key':
		raise GrocyError('Only an API key can name itself')
	name = apikeys.clean_description(body.get('name'))
	if not name:
		raise GrocyError('Give the key a name')
	row = ctx.db.one('SELECT id, description FROM api_keys WHERE api_key = ?',
		[request.headers.get(API_KEY_HEADER) or request.query_params.get(API_KEY_HEADER)])
	if row is None:
		raise GrocyError('Only an API key can name itself')
	if not apikeys.made_by_basil(row['description']):
		return {'renamed': False, 'description': row['description']}
	with ctx.db.transaction():
		apikeys.rename_key(ctx.db, row['id'], name)
	return {'renamed': True, 'description': name}


@router.get('/me/nav', **doc(Nav, tag='Me', summary="The caller's menu order", errors=(401,)))
def my_nav(ctx: Ctx = Depends(get_ctx)):
	"""The caller's menu order, which follows them to every app: ids such as "scan", "recipes" or
	"entity/3" (Basil Web's). Apps drop ids they don't show and add any missing at the end."""
	return {'items': preferences.nav_order(ctx.db, ctx.user_id)}


@router.put('/me/nav', **doc(Nav, body=Nav, tag='Me', summary='Save it', errors=(400, 401)))
def set_my_nav(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	items = preferences.clean_nav_order(body.get('items'))
	with ctx.db.transaction():
		preferences.set_nav_order(ctx.db, ctx.user_id, items)
	return {'items': items}


@router.get('/me/start', **doc(Start, tag='Me', summary="The menu item the caller's apps open to", errors=(401,)))
def my_start(ctx: Ctx = Depends(get_ctx)):
	"""The menu item the caller's apps open to, an id from the same set as /me/nav's. An app that
	can't show it (a module set to None, a deleted list) opens to its own default instead."""
	return {'screen': preferences.start_screen(ctx.db, ctx.user_id)}


@router.put('/me/start', **doc(Start, body=Start, tag='Me', summary='Save it', errors=(400, 401)))
def set_my_start(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	screen = preferences.clean_start_screen(body.get('screen'))
	with ctx.db.transaction():
		preferences.set_start_screen(ctx.db, ctx.user_id, screen)
	return {'screen': screen}


@router.get('/me/views', **doc(Views, tag='Me', summary="How the caller's lists are shown", errors=(401,)))
def my_views(ctx: Ctx = Depends(get_ctx)):
	"""How the caller likes their lists shown: Stock's sort, Chores by when or by person, and each custom
	entity's list, grid or tiles. Unknown entity ids (a deleted list) are dropped by the server."""
	return preferences.views(ctx.db, ctx.user_id)


@router.put('/me/views', **doc(Views, body=Views, tag='Me', summary='Save any of them; one left out stays, null resets', errors=(400, 401)))
def set_my_views(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	views = preferences.clean_views(body)
	with ctx.db.transaction():
		preferences.set_views(ctx.db, ctx.user_id, views)
		return preferences.views(ctx.db, ctx.user_id)


@router.get('/me/modules', **doc(Modules, tag='Me', summary="The caller's level for each module and custom entity", errors=(401,),
	params=[query('mine', '1 to be told Mine as "mine" (feature access_mine); it is "view" without, for apps that predate it')]))
def my_modules(request: Request, ctx: Ctx = Depends(get_ctx)):
	"""What the caller may do in each module, for an app to show or hide it. A module the server has
	switched off (a grocy feature flag) is "none" for everyone."""
	flags = {m[0]: m[2] for m in module_access.MODULES}
	mine = request.query_params.get('mine') in ('1', 'true')
	out = {}
	for key, _ in module_access.all_modules(ctx.db):
		flag = flags.get(key)
		out[key] = 'none' if flag and not ctx.config[flag] else module_access.reported(ctx.users.module_level(key), mine)
	return out


# ------------------------------------------------------------------ school meals

DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def _day(value, name: str) -> str | None:
	if value in (None, ''):
		return None
	if not isinstance(value, str) or not DAY.match(value):
		raise GrocyError(f'{name} must be a date, YYYY-MM-DD')
	return value


@router.get('/school-meals/hidden', **doc(HiddenSchoolMeals, tag='School meals', summary='The school meals hidden from the meal plan',
	errors=(400, 401, 403), params=[query('from', 'First day, YYYY-MM-DD; today without'), query('to', 'Last day, YYYY-MM-DD')]))
def hidden_school_meals(request: Request, ctx: Ctx = Depends(get_ctx)):
	"""A school meal (services/school_menus.py) that a person deleted is hidden for its day: the server doesn't
	add it back. These are the ones an app can offer to show again."""
	ctx.require_module('meal_plan', 'view')
	start = _day(request.query_params.get('from'), 'from')
	end = _day(request.query_params.get('to'), 'to')
	return {'meals': school_menus.hidden(ctx.db, start, end)}


@router.post('/school-meals/show', **doc(SchoolMealShown, body=SchoolMealShow, tag='School meals', summary='Put a hidden school meal back in the meal plan',
	errors=(400, 401, 403, 404)))
def show_school_meal(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require_module('meal_plan', 'edit')
	day = _day(body.get('day'), 'day')
	section = body.get('section_id')
	if not day or not isinstance(section, int) or isinstance(section, bool):
		raise GrocyError('Give day (YYYY-MM-DD) and section_id')
	with ctx.db.transaction():
		return {'created_object_id': school_menus.show(ctx.db, day, section)}


@router.put('/school-meals/{entry_id}/kids', **doc(SchoolMealKids, body=SchoolMealKidsChange, tag='School meals',
	summary="Who's having a school meal: some of its school's users", errors=(400, 401, 403, 404)))
def set_school_meal_kids(entry_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""A school meal comes tagged with its school's users (the admin page's School menus); untag one for a
	day, e.g. a kid who brings lunch from home."""
	ctx.require_module('meal_plan', 'edit')
	kids = body.get('kids')
	if not isinstance(kids, list) or any(isinstance(k, bool) or not isinstance(k, int) for k in kids):
		raise GrocyError('Give kids: a list of user ids')
	with ctx.db.transaction():
		return {'kids': school_menus.set_kids(ctx.db, ctx.config, entry_id, kids)}


# ---------------------------------------------------------------- log fields

def _log_entity(ctx: Ctx, entity_id, level: str) -> dict:
	row = ctx.db.get('userentities', entity_id)
	if row is None:
		raise GrocyError('No such custom entity', 404)
	ctx.require_module(module_access.entity_module(row['id']), level)
	return row


def _mine_item(ctx: Ctx, entity_row: dict, object_id):
	"""With Mine on the entity (services/module_access.py), only the items that name the caller are theirs to log on."""
	if ctx.users.module_level(module_access.entity_module(entity_row['id'])) != 'mine':
		return
	item = ctx.db.get('userobjects', object_id)
	if item is None or item.get('userentity_id') != entity_row['id']:
		raise GrocyError('Item not found', 404)
	ctx.users.require_item(item)


def _manages(ctx: Ctx, entity_row: dict) -> bool:
	"""Whether the caller manages the entity, and so may log, and delete entries, for anyone, not only themselves."""
	return module_access.at_least(ctx.users.module_level(module_access.entity_module(entity_row['id'])), 'manage')


@router.get('/userfields/{field_id}/as-people', **doc(PeoplePreview, tag='Custom fields',
	summary='What a field changed into a people field would keep', errors=(401, 403, 404)))
def people_preview(field_id: int, ctx: Ctx = Depends(get_ctx)):
	"""Each value is split into names and each matched to a user by first name, username, last name or full name;
	a name that matches no one is dropped when the field's type becomes "user". Asked before saving that change."""
	f = ctx.db.get('userfields', field_id)
	if f is None:
		raise GrocyError('No such field', 404)
	entity = str(f['entity'])
	row = ctx.db.one('SELECT id FROM userentities WHERE name = ?', [entity[len('userentity-'):]]) if entity.startswith('userentity-') else None
	if row:
		ctx.require_module(module_access.entity_module(row['id']), 'manage')
	else:
		ctx.require('ADMIN')
	return people_field.preview(ctx.db, field_id)


@router.get('/field-log/{entity_id}', **doc(FieldLog, tag='Log fields', summary="A custom entity's log fields and their entries",
	errors=(401, 403, 404)))
def get_field_log(entity_id: int, object_id: int | None = None, since: str | None = None, ctx: Ctx = Depends(get_ctx)):
	"""Who logged how much, and when, on the entity's log fields: of one item, or of all for a report; since a
	date if given. People are the server's users, to say who an entry was."""
	row = _log_entity(ctx, entity_id, 'view')
	return {**field_log.entries(ctx.db, row, object_id, since), 'me': ctx.user_id, 'manage': _manages(ctx, row)}


@router.post('/field-log', **doc(FieldLogAdded, body=FieldLogAdd, tag='Log fields', summary='Log an entry on an item',
	errors=(400, 401, 403, 404)))
def add_field_log(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""The field's value becomes the total of its entries. Without amount, the field's step is logged; without
	user_id, it's the caller's, and null logs it as no one's. Only someone who manages the list logs for someone else."""
	f = field_log.field(ctx.db, body.get('field_id'))
	row = _log_entity(ctx, field_log.entity_id(ctx.db, f), 'mine')
	if body.get('user_id', ctx.user_id) != ctx.user_id and not _manages(ctx, row):
		raise GrocyError('You can only log for yourself here: ask someone who manages this list', 403)
	object_id = body.get('object_id')
	if isinstance(object_id, bool) or not isinstance(object_id, int):
		raise GrocyError('Give object_id: the item')
	_mine_item(ctx, row, object_id)
	with ctx.db.transaction():
		return field_log.add(ctx.db, f, object_id, body, ctx.user_id)


@router.delete('/field-log/{entry_id}', **doc(FieldLogRemoved, tag='Log fields', summary='Delete an entry',
	errors=(401, 403, 404)))
def delete_field_log(entry_id: int, ctx: Ctx = Depends(get_ctx)):
	r = ctx.db.get('basil_field_log', entry_id)
	if r is None:
		raise GrocyError('No such entry', 404)
	row = _log_entity(ctx, field_log.entity_id(ctx.db, field_log.field(ctx.db, r['field_id'])), 'mine')
	if r['user_id'] != ctx.user_id and not _manages(ctx, row):
		raise GrocyError("You can only delete your own entries here: ask someone who manages this list", 403)
	_mine_item(ctx, row, r['object_id'])
	with ctx.db.transaction():
		return field_log.remove(ctx.db, entry_id)[1]


# ------------------------------------------------------------------ dashboards

@router.get('/dashboard', **doc(Dashboard, tag='Dashboards', summary='Figures over a period, each beside the period before',
	errors=(400, 401, 403), params=[query('days', 'How many days, to today: 1 to 731; 30 without', {'type': 'integer'}),
		query('to', 'Last day, YYYY-MM-DD; today without')]))
def get_dashboard(days: str = '30', to: str | None = None, ctx: Ctx = Depends(get_ctx)):
	"""Spent, thrown out and used in time for stock, and items added, Log field totals and pick-from-a-list
	counts for each custom entity turned on for the dashboard. Needs View on Dashboards; past that, a section
	the caller can't view is left out, so the answer is never refused for that."""
	ctx.require_module('dashboards', 'view')
	return dashboard.dashboard(ctx, days, to)


@router.get('/dashboard/insights', **doc(DashboardInsights, tag='Dashboards', summary="Gemini's insights into one "
	"section's figures, with the server's key", errors=(400, 401, 403, 404, 424), params=[
		query('section', 'stock, or entity:<id>; the first section the caller can view without'),
		query('days', 'How many days, to today: 1 to 731; 30 without', {'type': 'integer'}),
		query('to', 'Last day, YYYY-MM-DD; today without'),
		query('refresh', '1 asks Gemini again rather than using the insights kept for the same figures')]))
def get_dashboard_insights(request: Request, section: str | None = None, days: str = '30', to: str | None = None,
		refresh: str | None = None, ctx: Ctx = Depends(get_ctx)):
	"""A few short sentences Gemini writes about one dashboard section: the same figures GET /dashboard gives the
	caller, sent to Google with the server's key. Needs View on Dashboards, a Gemini key on the server and AI
	allowed for the caller (feature "dashboard_insights" says so). 404 without a key or without the section,
	403 when the caller may not use AI; 424 when Gemini fails (not 502-504, which apps take for an unreachable server)."""
	ctx.require_module('dashboards', 'view')
	# Tests point this at a fake Google instead of the network
	client = getattr(request.app.state, 'gemini_http_client', None)
	return dashboard_insights.insights(ctx, client, section, days, to, refresh in ('1', 'true'))


# ------------------------------------------------------------------ recently added products

@router.get('/products/recent', **doc(RecentProducts, tag='Recently added', summary='Products made since they were last looked over', errors=(401, 403)))
def recent_products(ctx: Ctx = Depends(get_ctx)):
	"""Recently added: the products waiting to be looked over, newest first, with when they were made, who made
	them and how they were connected, and the fields the list can fix (name, brand, group, location, picture).
	Needs Manage on stock (admins have it)."""
	ctx.require_module('stock', 'manage')
	items = product_review.waiting(ctx.db)
	return {'count': len(items), 'items': items}


@router.get('/products/recent/count', **doc(RecentCount, tag='Recently added', summary='How many products are waiting to be looked over', errors=(401, 403)))
def recent_products_count(ctx: Ctx = Depends(get_ctx)):
	"""The number the apps' menus show beside Recently added. Needs Manage on stock."""
	ctx.require_module('stock', 'manage')
	return {'count': product_review.count(ctx.db)}


@router.post('/products/recent/reviewed', **doc(ProductsReviewedResult, body=ProductsReviewed, tag='Recently added',
	summary='Mark products looked over', errors=(400, 401, 403)))
def recent_products_reviewed(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""Takes products off Recently added, for everyone: {"product_ids": [...]} (the ones dismissed, or the one
	whose fix was just saved), or {"all": true}. Ones already looked over, or gone, are skipped. Needs Manage on stock."""
	ctx.require_module('stock', 'manage')
	ids = product_review.clean_ids(body)
	with ctx.db.transaction():
		done = product_review.mark_reviewed(ctx.db, ctx.user_id, ids)
	return {'reviewed': done, 'count': product_review.count(ctx.db)}


# ------------------------------------------------------------------ sharing with Open Food Facts

def _off_product(ctx: Ctx, product_id: int) -> dict:
	"""The product, for someone who looks products over (Manage on stock), on a server with an OFF account."""
	ctx.require_module('stock', 'manage')
	if not off_contribute.configured(ctx.config):
		raise GrocyError('Sharing with Open Food Facts is off on this server. An admin can set up an account for it on '
			'the admin page.', 404)
	row = ctx.db.one('SELECT id, name, brand FROM products WHERE id = ?', [product_id])
	if row is None:
		raise GrocyError(f'There is no product {product_id}', 404)
	return row


def _off_client(request: Request, ctx: Ctx) -> off_contribute.Client:
	# Tests point this at a fake Open Food Facts instead of the network
	return off_contribute.Client(ctx.config, getattr(request.app.state, 'off_http_client', None))


@router.get('/off/products/{product_id}', **doc(OffPreview, tag='Open Food Facts',
	summary='What Open Food Facts has for a product\'s barcodes, and what Basil would fill', errors=(401, 403, 404)))
def off_preview(product_id: int, request: Request, ctx: Ctx = Depends(get_ctx)):
	"""Asks OFF about each of the product's barcodes (one read each): what it has, which fields and photos it
	lacks, Basil's values for those, and earlier contributions. Needs Manage on stock; feature "off_contribute"."""
	row = _off_product(ctx, product_id)
	return off_contribute.preview(ctx.db, ctx.config, row, _off_client(request, ctx))


@router.post('/off/products/{product_id}', **doc(OffSent, body=OffSend, tag='Open Food Facts',
	summary='Send Open Food Facts what the package says, with a front photo', errors=(400, 401, 403, 404, 409, 502)))
def off_send(product_id: int, request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""Makes the product on OFF, or adds the fields and photos OFF lacks; never overwrites what OFF has. A front
	photo and "confirmed": true are required. 409 when there's nothing left to send; 502 when OFF can't be
	reached or refuses (recorded as failed). Needs Manage on stock."""
	row = _off_product(ctx, product_id)
	req = off_contribute.clean_send(body, ctx.db, row['id'])
	try:
		return off_contribute.send(ctx.db, ctx.config, row['id'], req, _off_client(request, ctx), ctx.user_id)
	except off_contribute.OffError as ex:
		log.warning('Open Food Facts: %s', ex)
		return _error(502, str(ex))


@router.post('/off/products/{product_id}/decline', **doc(OffDeclined, body=OffDecline, tag='Open Food Facts',
	summary='Not this one: stop offering the product', errors=(400, 401, 403, 404)))
def off_decline(product_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	row = _off_product(ctx, product_id)
	code = body.get('barcode')
	if code is not None and not isinstance(code, str):
		raise GrocyError('barcode must be text')
	with ctx.db.transaction():
		return {'barcodes': off_contribute.decline(ctx.db, ctx.config, row['id'], code.strip() if code else None, ctx.user_id)}


# ------------------------------------------------------------------ chore log

CHORE_EXECUTIONS_MAX = 5000


@router.post('/chores/executions/delete', **doc(ChoreExecutionsDeleted, body=ChoreExecutionsDelete, tag='Chores',
	summary='Remove chore executions from the log for good', errors=(400, 401, 403)))
def chore_executions_delete(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""Removes executions from the chore log, say ones an automation logged by mistake: grocy can only undo them,
	which leaves each in the log, and in Activity, marked undone. Ones not in the log are skipped. The chores'
	next turns are worked out again. Needs Manage on chores."""
	ctx.require_module('chores', 'manage')
	ids = body.get('execution_ids')
	if not isinstance(ids, list) or not ids:
		raise GrocyError('Send {"execution_ids": [1, 2]}')
	if len(ids) > CHORE_EXECUTIONS_MAX:
		raise GrocyError(f'At most {CHORE_EXECUTIONS_MAX} executions at a time')
	if not all(isinstance(i, int) and not isinstance(i, bool) for i in ids):
		raise GrocyError('execution_ids must be chore execution ids')
	with ctx.db.transaction():
		deleted = ChoresService(ctx).delete_executions(sorted(set(ids)))
	return {'deleted': deleted}


# ------------------------------------------------------------------ activity

@router.get('/activity', **doc(Activity, tag='Activity', summary="What's happened across the household, newest first", errors=(400, 401, 403),
	params=[query('sources', 'Comma-separated source ids to show (Activity.sources); all of the caller\'s without'),
		query('before', 'The next an earlier page gave, for the page after it'),
		query('limit', 'Entries a page, 1 to 200; 100 without', {'type': 'integer'}),
		query('user', 'Only what these people did: repeat it for each, a users.id as Activity.people lists them, or "none" for '
			'entries with no one (the school menu sync\'s)', {'type': 'array', 'items': {'type': 'string'}}),
		query('via', 'Only what came from these devices: repeat it for each, as an entry\'s via says it (Activity.devices lists '
			'them): "Basil Web", "Basil Capture · Kitchen", "School menus" for the school menu sync',
			{'type': 'array', 'items': {'type': 'string'}}),
		query('via_none', '1: also entries with no device', {'type': 'integer'}),
		query('since', 'Only from this day on, YYYY-MM-DD, server time'),
		query('until', 'Only up to and including this day, YYYY-MM-DD'),
		query('q', 'Only entries with all these words in what they say, their detail, who or the device')]))
def activity_feed(request: Request, ctx: Ctx = Depends(get_ctx)):
	"""Activity: stock changes, new products, shopping, recipes, the meal plan, chores, custom entities' items and
	logs, and for admins people, keys, devices and sign-ins, each with who did it and how they were connected.
	Someone sees the modules they manage; an admin sees everything. Refused (403) for someone who manages nothing."""
	q = request.query_params
	wanted, cursor, limit = activity.clean_query(q.get('sources'), q.get('before'), q.get('limit'))
	filters = activity.clean_filters(q.getlist('user'), q.getlist('via'), q.get('via_none'), q.get('since'), q.get('until'),
		q.get('q'))
	return activity.feed(ctx, wanted, cursor, limit, filters)


# ------------------------------------------------------------------ recipe requests

@router.get('/recipes/requests', **doc(RecipeRequests, tag='Recipes', summary='Recipes people asked for, most wanted first', errors=(401, 403)))
def recipe_requests_get(ctx: Ctx = Depends(get_ctx)):
	"""Each recipe someone asked to have made, with how many asked, who, and whether the caller did. A
	recipe's requests clear when one of its meal plan entries is marked done. Needs View on Recipes."""
	ctx.require_module('recipes', 'view')
	return recipe_requests.requests(ctx.db, ctx.user_id)


@router.put('/recipes/{recipe_id}/request', **doc(RecipeRequest, tag='Recipes', summary='Ask for a recipe to be made', errors=(401, 403, 404)))
def recipe_request_put(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	"""Adds the caller's request, once: asking again changes nothing. It stays until the recipe is marked done
	on the meal plan. Needs View on Recipes."""
	ctx.require_module('recipes', 'view')
	with ctx.db.transaction():
		return recipe_requests.request(ctx.db, recipe_id, ctx.user_id)


@router.delete('/recipes/{recipe_id}/request', **doc(RecipeRequest, tag='Recipes', summary="Take back one's own request", errors=(401, 403, 404)))
def recipe_request_delete(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	"""Removes the caller's request for it; anyone else's stay. Needs View on Recipes."""
	ctx.require_module('recipes', 'view')
	with ctx.db.transaction():
		return recipe_requests.withdraw(ctx.db, recipe_id, ctx.user_id)


# ------------------------------------------------------------------ recipe steps

@router.get('/recipes/{recipe_id}/steps', **doc(RecipeSteps, tag='Recipes', summary="A recipe's instructions as steps", errors=(401, 403, 404)))
def recipe_steps_get(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	"""The steps saved for cooking mode, or, for a recipe without them or whose description was edited
	elsewhere since (grocy's own page), the description's paragraphs, lines or list items."""
	if not module_access.at_least(ctx.users.module_level('recipes'), 'view'):
		ctx.require_module('meal_plan', 'view')  # the meal plan can open its recipes
	return recipe_steps.read(ctx.db, recipe_id)


@router.put('/recipes/{recipe_id}/steps', **doc(RecipeSteps, body=RecipeStepsChange, tag='Recipes', summary='Save them, and the description to match',
	errors=(400, 401, 403, 404)))
def recipe_steps_put(recipe_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""Saves the steps in order, blank ones dropped, and writes them into the recipe's description as a
	numbered list, so grocy still shows them. [] clears both."""
	ctx.require_module('recipes', 'edit')
	steps = recipe_steps.clean(body.get('steps'))
	with ctx.db.transaction():
		return recipe_steps.write(ctx.db, recipe_id, steps)


@router.get('/recipes/{recipe_id}/text-ingredients', **doc(TextIngredients, tag='Recipes',
	summary="A recipe's text-only ingredients, linked to no product", errors=(401, 403, 404)))
def recipe_text_ingredients_get(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	"""The ingredients written in the recipe that no product stands for (one imported from a photo or file keeps
	here what the household has none of). No stock is checked for them."""
	if not module_access.at_least(ctx.users.module_level('recipes'), 'view'):
		ctx.require_module('meal_plan', 'view')  # the meal plan can open its recipes
	return recipe_text_ingredients.read(ctx.db, recipe_id)


@router.put('/recipes/{recipe_id}/text-ingredients', **doc(TextIngredients, body=TextIngredients, tag='Recipes',
	summary='Save them', errors=(400, 401, 403, 404)))
def recipe_text_ingredients_put(recipe_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""Replaces the list, in order, blank names dropped; [] clears it. Linking one to a product is adding an
	ingredient row for it (/objects/recipes_pos) and saving the list without it."""
	ctx.require_module('recipes', 'edit')
	items = recipe_text_ingredients.clean(body.get('ingredients'))
	with ctx.db.transaction():
		return recipe_text_ingredients.write(ctx.db, recipe_id, items)


@router.post('/recipes/{recipe_id}/picture-from-pdf', **doc(RecipePicture, tag='Recipes', raw_body='application/pdf',
	summary="The recipe's picture from a PDF: its largest photo", errors=(400, 401, 403, 404),
	params=[query('page', 'Only this page, from 0; every page without it', {'type': 'integer'})]))
def recipe_picture_from_pdf(recipe_id: int, page: int | None = None, body: bytes = Depends(raw_body), ctx: Ctx = Depends(get_ctx)):
	"""For a recipe imported from a PDF: the apps can't cut the dish photo out of a PDF page as they do from a
	picture, so the server takes the largest image embedded in the PDF (or in one page of it), at most 1024 px, as
	the recipe's picture: a recipe card's dish photo is its biggest. 404 when there's none (a scanned PDF is one image
	a page: that's not taken)."""
	ctx.require_module('recipes', 'edit')
	with ctx.db.transaction():
		return pdf_pictures.save_recipe_picture(ctx.db, ctx.config.storage_path, recipe_id, body, page)


@router.post('/recipes', **doc(RecipeMade, body=RecipeFromIdea, tag='Recipes', summary='A new recipe from a meal idea, its ingredients matched to products',
	errors=(400, 401, 403)))
def recipe_from_idea(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""For a meal idea a person picks (Gemini's, in the apps): the recipe, its steps, and an ingredient row
	for each ingredient, on the product of that name or the stock item the idea named. One no product
	matches becomes a new product, so it shows as missing and can go on the shopping list; a pantry staple
	or water that matches none is left out ("skipped"), and so is any new one for a user who can't add
	products. Amounts are in the ingredient's unit where the product converts to it; otherwise the row
	shows the amount as written and only checks that some is in stock."""
	ctx.require_module('recipes', 'edit')
	with ctx.db.transaction():
		return recipe_steps.create_recipe(ctx, body)


@router.get('/recipes/amount-checks', **doc(AmountChecks, tag='Recipes', summary='Ingredient amounts that look like the wrong unit',
	errors=(401, 403), params=[query('recipe_id', 'Only this recipe\'s; every normal recipe\'s without it', {'type': 'integer'})]))
def recipe_amount_checks(recipe_id: int | None = None, ctx: Ctx = Depends(get_ctx)):
	"""Ingredient rows whose amount likely means a count of something smaller than the product's stock unit:
	"piece" when the product has a unit for one piece (2 eggs stored as 2 Packs), "bulk" when it has none
	and the row asks for 2 or more Bags or Loaves. Servings multiply these, so the apps ask about them, with a
	fix. One someone kept as it is isn't listed again."""
	if not module_access.at_least(ctx.users.module_level('recipes'), 'view'):
		ctx.require_module('meal_plan', 'view')  # the meal plan can open its recipes
	return {'checks': recipe_amounts.checks(ctx.db, recipe_id)}


@router.post('/recipes/amount-checks/{recipe_pos_id}', **doc(AmountChecks, body=AmountCheckAction, tag='Recipes',
	summary='Fix an ingredient amount, or keep it as it is', errors=(400, 401, 403)))
def recipe_amount_check_settle(recipe_pos_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	"""Fixes the row as its check says, or keeps its amount ("keep"), so it isn't asked about again.
	-> the checks left on its recipe"""
	ctx.require_module('recipes', 'edit')
	with ctx.db.transaction():
		recipe_id = recipe_amounts.settle(ctx.db, recipe_pos_id, str(body.get('action') or ''))
		return {'checks': recipe_amounts.checks(ctx.db, recipe_id)}


# ------------------------------------------------------------------ recipe sharing

@router.get('/recipes/{recipe_id}/share', **doc(RecipeShare, tag='Recipes', summary="A recipe's public link, if it has one", errors=(401, 403, 404)))
def recipe_share_get(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	"""Whether anyone with a link can see the recipe, and the link."""
	ctx.require_module('recipes', 'view')
	return recipe_shares.state(ctx.db, ctx.config, recipe_id)


@router.put('/recipes/{recipe_id}/share', **doc(RecipeShare, tag='Recipes', summary='Share a recipe as a public link', errors=(401, 403, 404)))
def recipe_share_put(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	"""Gives the recipe a link anyone can open without signing in, showing its card: name, picture, servings,
	ingredients and steps, nothing else of the household's. Sharing it again gives the same link."""
	ctx.require_module('recipes', 'edit')
	with ctx.db.transaction():
		return recipe_shares.share(ctx.db, ctx.config, recipe_id, ctx.user_id)


@router.delete('/recipes/{recipe_id}/share', **doc(RecipeShare, tag='Recipes', summary='Stop sharing a recipe', errors=(401, 403, 404)))
def recipe_share_delete(recipe_id: int, ctx: Ctx = Depends(get_ctx)):
	"""The link stops working for good: sharing again makes a new one."""
	ctx.require_module('recipes', 'edit')
	with ctx.db.transaction():
		return recipe_shares.revoke(ctx.db, ctx.config, recipe_id)


# No key for these two: the token in the link is what lets anyone see the one recipe it shares. Answers aren't
# cached, so a link stops working as soon as sharing stops.
PUBLIC_HEADERS = {'Cache-Control': 'no-cache', 'Referrer-Policy': 'no-referrer', 'X-Robots-Tag': 'noindex'}


def _shared(request: Request, token: str):
	db = Database(request.app.state.config.db_path)
	try:
		recipe = recipe_shares.recipe_for(db, token)
		if recipe is None:
			raise GrocyError('This recipe is not shared', 404)
		return db, recipe
	except Exception:
		db.close()
		raise


@router.get('/shared/{token}', **doc(SharedRecipe, tag='Recipes', summary='A shared recipe, without a key', errors=(404,), no_auth=True))
def shared_recipe(token: str, request: Request):
	"""The card of the recipe this link shares, for anyone who has the link. 404 for a link that never was
	one, or whose sharing stopped."""
	db, recipe = _shared(request, token)
	try:
		return JSONResponse(recipe_shares.public(db, recipe), headers=PUBLIC_HEADERS)
	finally:
		db.close()


@router.get('/shared/{token}/picture', **doc(tag='Recipes', summary="A shared recipe's picture, without a key", errors=(404,), no_auth=True,
	media='image/*', params=[query('size', 'Fit it in a square this many pixels wide, 64 to 1600; the picture as stored without it', {'type': 'integer'})]))
def shared_recipe_picture(token: str, request: Request, size: int | None = None):
	db, recipe = _shared(request, token)
	db.close()
	name = recipe.get('picture_file_name')
	if not name:
		raise GrocyError('This recipe has no picture', 404)
	files = FilesService(request.app.state.config.storage_path)
	try:
		if size:
			px = max(64, min(1600, int(size)))
			path = files.downscaled('recipepictures', name, px, px)
		else:
			path = files.path('recipepictures', name)
	except GrocyError:
		raise GrocyError('This recipe has no picture', 404)
	if not path.exists():
		raise GrocyError('This recipe has no picture', 404)
	return FileResponse(path, media_type=content_type(path), headers=PUBLIC_HEADERS)
