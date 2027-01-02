"""/system/... and the OpenAPI specification. Port of grocy's SystemApiController."""

from __future__ import annotations

import datetime as dt
import platform
import sqlite3
import time

from fastapi import APIRouter, Depends, Request, Response

from ..config import GROCY_API_VERSION, VERSION
from ..context import Ctx
from ..deps import get_ctx
from ..errors import GrocyError
from ..services import catalogs, gemini, off_contribute
from ..apidoc import build_spec

router = APIRouter()


@router.get('/openapi/specification')
def openapi_specification(request: Request):
	"""This server's whole API: grocy's spec for the grocy-compatible routes, with Basil's own merged in
	(apidoc.build_spec). Built once."""
	state = request.app.state
	if getattr(state, 'openapi_spec', None) is None:
		state.openapi_spec = build_spec(request.app)
	return state.openapi_spec


@router.get('/system/info')
def system_info(request: Request, ctx: Ctx = Depends(get_ctx)):
	return {
		'grocy_version': GROCY_API_VERSION,
		'php_version': 'Python ' + platform.python_version(),
		'sqlite_version': sqlite3.sqlite_version,
		'db_version': ctx.db.scalar('SELECT MAX(migration) FROM migrations WHERE migration < 8888'),
		'os': f'{platform.system()} {platform.release()} {platform.version()} {platform.machine()}',
		'client': request.headers.get('user-agent', 'unknown'),
		# basil-server's own; grocy has no such object. Clients hide what `features` doesn't list.
		'server': {'name': 'basil-server', 'version': VERSION, 'features': [
			f for f, on in (
				('gemini', gemini.available(ctx)),
				('barcode_lookup', catalogs.enabled(ctx.config)),
				('product_brand', True),  # products.brand (migration 9003)
				('product_flags', True),  # products.leftover and products.do_not_buy (migration 9003)
				# products.parent_product and .bulk, product_groups.expiration_strategy and
				# product_barcodes.auto_print_label (migration 9009)
				('product_fields', True),
				# meal_plan.instructions, .ai_generated and .picture_file_name: no meal_plan custom fields (migration 9039)
				('meal_fields', True),
				('duplicate_names', True),  # products may share a name; barcodes tell them apart (migration 9037)
				('key_names', True),  # PUT /api/basil/me/key, PUT /api/admin/api-keys/{id}
				('nav_order', True),  # /api/basil/me/nav: each user's menu order (migration 9010)
				('field_scan', True),  # userfields.scan_barcode (migration 9012)
				('field_lookup', True),  # userfields.lookup and /api/basil/lookup (migration 9012)
				# The admin saved a TMDB key: the movies lookup uses TMDB, whose logo and notice the apps' About shows
				('tmdb', bool(ctx.config.tmdb_api_key)),
				('field_log', True),  # userfields.log and /api/basil/field-log (migration 9024)
				# custom fields of type "user": the ids of users; /api/basil/userfields/{id}/as-people
				('user_fields', True),
				# meal_plan_sections.suggest: a meal period Plan doesn't offer to fill; userentities.print_labels:
				# a list whose items don't print labels (migration 9027)
				('meal_suggest', True),
				('label_switch', True),
				# item codes and labels for custom entities, /api/basil/items (migration 9015)
				('item_labels', True),
				('codes_on_cards', True),  # userentities.codes_on_cards: a list's cards may leave out item codes (migration 9018)
				# /api/basil/dashboard, and userentities.show_on_dashboard (migration 9028)
				('dashboards', True),
				# /api/basil/dashboard/insights: Gemini's sentences about the figures, with the server's key
				('dashboard_insights', gemini.available(ctx)),
				# chores.paused_from and paused_until: a chore paused for a stretch of days (migration 9030)
				('chore_pause', True),
				# shopping_list.product_group_id and shopping_location_id: a note's group and store (migration 9033)
				('shopping_note_details', True),
				# store labels (deli, meat counter): by-barcode finds another package of the same item, and
				# catalogs aren't asked about them (services/variable_measure.py)
				('variable_measure', True),
				# GS1 QR (Digital Link) and Data Matrix codes: by-barcode finds the product by the GTIN inside, and
				# catalogs are asked about the GTIN (services/gs1.py)
				('gs1_codes', True),
				('start_screen', True),
				('view_prefs', True),  # /api/basil/me/views: each user's sort and list views (migration 9013)  # /api/basil/me/start: the screen each user's apps open to (migration 9011)
				('device_pairing', True),  # /api/basil/devices (migration 9004)
				('bulk_items', True),  # /api/basil/bulk: Basil Bulk's products and their stock in one answer
				('product_review', True),  # /api/basil/products/recent: Recently added (migration 9034)
				('activity', True),  # /api/basil/activity: what's happened, by module (migration 9035)
				('activity_filters', True),  # /api/basil/activity?user=&via=, and its people and devices
				# several people and devices at once, no one and no device, since/until days and q words
				('activity_filters_2', True),
				('chore_log_delete', True),  # POST /api/basil/chores/executions/delete
				# a purchase lowers or ticks its product's (or parent's) shopping list item, and undoing it puts the
				# item back (migration 9042): clients only refresh the list
				('purchase_settles_list', True),
				# meal_plan rows' basil_school, /api/basil/school-meals (migrations 9020, 9021)
				('school_meals', True),
				# /api/basil/recipes/{id}/steps and POST /api/basil/recipes (migration 9023)
				('recipe_steps', True),
				# /api/basil/recipes/amount-checks; recipes_pos.amount_checked, and an ingredient that only checks
				# some is in stock is missing one of its unit whatever the servings (migration 9031)
				('recipe_amount_checks', True),
				# /api/basil/recipes/requests and /recipes/{id}/request; cleared when marked done on the plan (migration 9032)
				('recipe_requests', True),
				# /api/basil/recipes/{id}/share, and /share/{token}: a recipe anyone with the link can see (migration 9043)
				('recipe_share', True),
				# /api/basil/recipes/{id}/text-ingredients: ingredients linked to no product; POST /api/basil/recipes takes
				# "create_products": false, links a brand's ingredient to its generic product, and labels a count (migration 9045)
				('recipe_text_ingredients', True),
				# POST /api/basil/recipes/{id}/picture-from-pdf: an imported PDF's dish photo as the recipe's picture
				('recipe_pdf_picture', True),
				# /api/basil/off/products/{id}: share a product with Open Food Facts from Activity review, only once the
				# admin set up the server's OFF account (migration 9044, services/off_contribute.py)
				('off_contribute', off_contribute.configured(ctx.config)),
				# /api/basil/attributions: the outside sources in use, for Settings › About › Attributions
				('attributions', True),
				('act_as', True),  # admins' BASIL-ACT-AS header; /api/admin/me says acting_by
				('module_access', True),  # /api/basil/me/modules; levels set on the admin page's Users card
				# Mine, between View and Edit, on Chores and custom entities; /api/basil/me/modules?mine=1 (migration 9038)
				('access_mine', True),
				('mcp', True),  # /mcp: the household as tools for AI assistants (routers/mcp.py)
				('user_options', True),  # /api/basil/me: scan_only and ai_allowed (migrations 9008 and 9002)
			) if on
		]},
	}


@router.get('/system/time')
def system_time(request: Request, ctx: Ctx = Depends(get_ctx)):
	raw = request.query_params.get('offset', '0')
	try:
		offset = int(raw)
	except ValueError:
		raise GrocyError('Query parameter "offset" is not a valid integer')
	ts = int(time.time()) + offset
	local = dt.datetime.fromtimestamp(ts)
	utc = dt.datetime.fromtimestamp(ts, dt.timezone.utc)
	with sqlite3.connect(':memory:') as mem:
		modifier = f'+{offset} seconds' if offset > 0 else f'{offset} seconds'
		sqlite_local = mem.execute("SELECT datetime('now', ?, 'localtime')", [modifier]).fetchone()[0]
	return {
		'timezone': time.tzname[time.daylight and time.localtime().tm_isdst],
		'time_local': local.strftime('%Y-%m-%d %H:%M:%S'),
		'time_local_sqlite3': sqlite_local,
		'time_utc': utc.strftime('%Y-%m-%d %H:%M:%S'),
		'timestamp': ts,
		'offset': offset,
	}


@router.get('/system/db-changed-time')
def db_changed_time(ctx: Ctx = Depends(get_ctx)):
	return {'changed_time': dt.datetime.fromtimestamp(ctx.db.changed_time()).strftime('%Y-%m-%d %H:%M:%S')}


@router.get('/system/config')
def system_config(ctx: Ctx = Depends(get_ctx)):
	config = ctx.config.effective_settings()
	config['LOCALE'] = config.get('DEFAULT_LOCALE', 'en')
	return config


@router.get('/system/localization-strings')
def localization_strings(ctx: Ctx = Depends(get_ctx)):
	# grocy serves its gettext catalog here; this server has no UI strings to translate
	return {}


@router.post('/system/log-missing-localization', status_code=204)
def log_missing_localization(ctx: Ctx = Depends(get_ctx)):
	return Response(status_code=204)
