"""Sign-in and API key management for the admin page. Not part of grocy's API: grocy does
these in its own web UI, so this server adds the routes (and `basil-server keys ...`).

	POST   /api/admin/login               {"username", "password"} -> {"token"}: send it as BASIL-SESSION
	POST   /api/admin/logout              ends the session in BASIL-SESSION
	GET    /api/admin/me                  who is signed in, how, and whether they still have the default password
	POST   /api/admin/password            {"current_password", "new_password"}: change your own password
	GET    /api/admin/api-keys            the caller's keys (all keys for ADMIN), without the secret
	GET    /api/admin/api-keys/{id}/key   one key's secret (own keys, or any key for ADMIN)
	PUT    /api/admin/api-keys/{id}       {"description"}: rename a key (own keys, or any key for ADMIN)
	GET    /api/admin/api-keys/{id}/qr?url=http://host:9283
	                                      grocy's key QR code (`<url>/api|<key>`, as an SVG), which Basil scans;
	                                      without url, it uses the public address
	PUT    /api/admin/settings            {"public_url": "https://basil.example.org", "gemini_api_key": "...", "tmdb_api_key": "...",
	                                       "barcode_providers": [{"id": "openfoodfacts", "on": true}, ...],
	                                       "label_printer_webhook": "http://host:8000/print", "off_user_id": "...",
	                                       "off_password": "...", "off_contact_email": "...", "off_staging": false,
	                                       "shopping_auto_add_below_min": true, "shopping_auto_add_list_id": 1}
	                                      (ADMIN; any may be left out, and "" clears it). barcode_providers is the
	                                      catalogs' order and switches; "barcode_lookup": true|false, from before
	                                      0.6.1, turns every catalog on or off and keeps the order. The shopping_auto_add
	                                      pair adds products below their minimum to that shopping list after any
	                                      change, whoever makes it (services/auto_add.py)
	POST   /api/admin/label-printer/test  prints a test label through the label printer webhook (ADMIN)
	GET    /api/admin/gemini              whether there's a Gemini key (only its end), and who may use it (ADMIN)
	GET    /api/admin/tmdb                whether there's a TMDB key for the movies lookup (only its end), and TMDB's
	                                      logo and notice (ADMIN)
	GET    /api/admin/off                 the Open Food Facts account (no password), contact email, staging switch and
	                                      the User-Agent every call to OFF sends (ADMIN). PUT /api/admin/settings sets
	                                      them: "off_user_id", "off_password", "off_contact_email", "off_staging"
	POST   /api/admin/off/test            signs in to OFF with the saved account -> {"ok", "server"} (ADMIN)
	PUT    /api/admin/users/{id}/ai       {"allowed": true|false}: may this user use the Gemini key (ADMIN)
	GET    /api/admin/users/{id}/modules  {"is_admin", "modules": [{"key", "name", "access"}]}: a user's level for
	                                      each module, custom entities included (ADMIN)
	PUT    /api/admin/users/{id}/modules  {"is_admin"?: bool, "scan_only"?: bool, "service"?: bool, "modules"?: {"stock": "view", "entity:3": "none"}}:
	                                      make them an admin or not, scan-only or not, and set levels (ADMIN; see
	                                      services/module_access.py)
	POST   /api/admin/grocy-import/check  {"url", "api_key"}: what an import from grocy would copy (ADMIN)
	POST   /api/admin/grocy-import        {"url", "api_key"}: replace everything with grocy's data, in the background (ADMIN)
	GET    /api/admin/grocy-import        how that's going (ADMIN)
	GET    /api/admin/database            database and storage sizes, row counts, backups and disk space (ADMIN)
	                                      (backing up and restoring: routers/admin_backups.py)
	GET    /api/admin/mqtt                the MQTT broker Capture devices use, without its password (ADMIN)
	PUT    /api/admin/mqtt                {"host", "port", "username", "password"?, "tls"}: set it; leave password
	                                      out to keep it, an empty host clears everything (ADMIN)
	POST   /api/admin/mqtt/test           connect to the broker with these settings (or the saved ones) (ADMIN)
	GET    /api/admin/school-menu         the schools whose menus go in the meal plan ("schools"; "settings" is the
	                                      first), each with its service, meals and users, the last
	                                      sync, the meals and the services to choose from (ADMIN)
	PUT    /api/admin/school-menu         {"schools": [{"service", "school", "building", "meals": {"Lunch": <section
	                                      id>, "Breakfast": null}, "users": [<user id>]}]}: look each school up and set
	                                      them, and sync soon; no schools clears them. One school without "schools"
	                                      works too (ADMIN; services/school_menus.py, menu_sources.py)
	GET    /api/admin/school-menu/types?service=&school=&building=
	                                      the item types the school's menu uses, with examples, and which show
	                                      (ADMIN; without school, the saved one)
	POST   /api/admin/school-menu/sync    sync the next 14 days now (ADMIN)
	GET    /api/admin/devices             paired devices, with their status (ADMIN)
	POST   /api/admin/devices/pairing-code  {"url": "http://192.168.1.10:9283"?} -> a code good for 10 minutes,
	                                      and its QR code (`basilpair:<url>/<code>`) for a Capture to scan (ADMIN)
	PUT    /api/admin/devices/{id}        {"name", "user_id", "topic_prefix", "settings": {...}}, any of them (ADMIN)
	DELETE /api/admin/devices/{id}        remove a device and revoke its key (ADMIN)
	POST   /api/admin/api-keys            {"description": "...", "user_id": 2?, "expires": "..."?} -> the new key
	DELETE /api/admin/api-keys/{id}       revoke (own keys, or any key for ADMIN)
"""

from __future__ import annotations

import io
import os
import re
import shutil
import socket
import time
from datetime import datetime

import segno
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from ..config import GROCY_API_VERSION, VERSION
from ..apidoc import (AdminMe, Allowed, ApiKey, CreatedKey, DatabaseMetrics, Device, DeviceChange, GeminiStatus, TmdbStatus, GrocySource, OffAccount, OffSignIn,
	ImportCheck, ImportJob, KeyRename, KeySecret, LabelData, Login, MqttChange, MqttSettings, MqttTested, NewKey, PairingCode,
	PairingCodeRequest, PasswordChange, SchoolMenu, SchoolMenuChange, SchoolMenuSynced, SchoolMenuTypes, Session, Settings, UserModules,
	UserModulesChange, doc, query)
from ..context import Ctx
from ..db import Database
from ..deps import SESSION_HEADER, get_ctx, json_body
from ..errors import GrocyError
from ..services import apikeys, auto_add, backups, catalogs, devices, field_lookup, gemini, grocy_import, labels, module_access, mqtt, off_contribute, school_menus, sessions
from ..services.common import is_iso_datetime
from ..services.stock import StockService
from ..services.users import find_by_username, verify_password

router = APIRouter(prefix='/admin')

DEFAULT_PASSWORD = 'admin'  # what grocy's first migration gives the admin user
MIN_PASSWORD_LENGTH = 8


def _lan_address() -> str | None:
	"""This machine's address on the local network, for a page opened at localhost. Connecting a UDP
	socket sends nothing; it only picks the interface that would be used."""
	try:
		with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
			s.connect(('192.0.2.1', 9))  # TEST-NET-1, never routed anywhere
			return s.getsockname()[0]
	except OSError:
		return None


def _own_key(ctx: Ctx, key_id: int) -> dict:
	row = ctx.db.get('api_keys', key_id)
	if row is None:
		raise GrocyError('API key does not exist', 404)
	if row['user_id'] != ctx.user_id:
		ctx.require('ADMIN')
	return row


def _clean_url(url: str | None) -> str:
	"""A server address like https://basil.example.org or http://192.168.1.10:9283, without /api."""
	url = (url or '').strip().rstrip('/')
	if url.endswith('/api'):
		url = url[:-4]
	if not url.lower().startswith(('http://', 'https://')) or len(url) <= len('https://') or '|' in url \
			or len(url) > 300 or any(c.isspace() for c in url):
		raise GrocyError('The address must look like https://basil.example.org or http://192.168.1.10:9283')
	return url


def _public_user(user: dict) -> dict:
	return {k: user.get(k) for k in ('id', 'username', 'first_name', 'last_name', 'display_name')}


@router.post('/login', **doc(Session, body=Login, tag='Sign-in', summary='Sign in with a username and password', errors=(400, 401), no_auth=True))
def login(request: Request, body: dict = Depends(json_body)):
	username = str(body.get('username') or '').strip()
	password = str(body.get('password') or '')
	db = Database(request.app.state.config.db_path)
	try:
		user = find_by_username(db, username)
		if user is None or not verify_password(user.get('password'), password):
			time.sleep(1)  # slows down guessing
			raise GrocyError('Wrong username or password', 401)
		with db.transaction():
			token = sessions.create(db, user['id'], request.headers.get('user-agent'))
		return {'token': token, 'user': _public_user(user)}
	finally:
		db.close()


@router.post('/logout', **doc(None, status=204, tag='Sign-in', summary='End the session in BASIL-SESSION', errors=(), no_auth=True))
def logout(request: Request):
	db = Database(request.app.state.config.db_path)
	try:
		with db.transaction():
			sessions.delete(db, request.headers.get(SESSION_HEADER))
	finally:
		db.close()
	return Response(status_code=204)


@router.get('/me', **doc(AdminMe, tag='Sign-in', summary='Who is signed in, how, and the server they are on', errors=(401,)))
def me(request: Request, ctx: Ctx = Depends(get_ctx)):
	https = getattr(request.app.state, 'https', None)
	return {
		'https': {'port': https['port'], 'names': https['tls'].names, 'expires': https['tls'].not_after} if https else None,
		'user': _public_user(ctx.user),
		'auth': ctx.auth,
		'is_admin': ctx.users.has_permission('ADMIN'),
		# The admin behind an Act as (BASIL-ACT-AS), so a client can show it and offer to stop
		'acting_by': _public_user(ctx.acting_by) if ctx.acting_by else None,
		'default_password': verify_password(ctx.user.get('password'), DEFAULT_PASSWORD),
		'server_version': VERSION,
		'grocy_api_version': GROCY_API_VERSION['Version'],
		# Running as a Home Assistant app: other apps reach it by its container's hostname
		'home_assistant': {'hostname': socket.gethostname()} if os.environ.get('SUPERVISOR_TOKEN') else None,
		'lan_address': _lan_address(),
		'public_url': ctx.config.public_url,
		# Whether /api/basil/barcode-lookup asks the public catalogs about unknown barcodes (any is on),
		# and which it asks, in order: [{"id", "name", "on"}]
		'barcode_lookup': catalogs.enabled(ctx.config),
		'barcode_providers': catalogs.providers(ctx.config),
		# The label printer webhook (grocy's LABEL_PRINTER_WEBHOOK), and whether the admin page or the settings set it
		'label_printer': {
			'webhook': labels.webhook(ctx.config) or None,
			'source': labels.webhook_source(ctx.config),
			'run_server': bool(ctx.config['LABEL_PRINTER_RUN_SERVER']),
			# Under Home Assistant, the brotherql_grocylabels add-on's address, which the page offers
			'suggested': labels.HOME_ASSISTANT_ADDON_WEBHOOK if os.environ.get('SUPERVISOR_TOKEN') else None,
		},
		# Products below their minimum go to this shopping list, for the whole household
		'shopping_auto_add': auto_add.settings(ctx.config, ctx.db),
	}


@router.put('/settings', **doc(None, body=Settings, status=204, tag='Server settings', summary='Public address, Gemini and TMDB keys, barcode catalogs, label printer, Open Food Facts account, shopping list auto-add (ADMIN)'))
def save_settings(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	if 'public_url' in body:
		raw = body.get('public_url')
		ctx.config.save_server_settings({'public_url': _clean_url(raw) if (raw or '').strip() else None})
	if 'gemini_api_key' in body:
		key = str(body.get('gemini_api_key') or '').strip()
		if key and not gemini.valid_key(key):
			raise GrocyError("That doesn't look like a Gemini API key (from aistudio.google.com)")
		ctx.config.save_server_settings({'gemini_api_key': key or None})
	if 'tmdb_api_key' in body:
		key = str(body.get('tmdb_api_key') or '').strip()
		if key and not field_lookup.valid_tmdb_key(key):
			raise GrocyError("That doesn't look like a TMDB API key or read access token (from themoviedb.org, Settings › API)")
		ctx.config.save_server_settings({'tmdb_api_key': key or None})
	if 'barcode_providers' in body:
		try:
			listed = catalogs.clean_providers(body['barcode_providers'])
		except ValueError as ex:
			raise GrocyError(str(ex))
		# barcode_providers replaces the old one switch
		ctx.config.save_server_settings({'barcode_providers': listed, 'barcode_lookup': None})
	elif 'barcode_lookup' in body:
		if not isinstance(body['barcode_lookup'], bool):
			raise GrocyError('barcode_lookup must be true or false')
		listed = [{'id': p['id'], 'on': body['barcode_lookup']} for p in catalogs.providers(ctx.config)]
		ctx.config.save_server_settings({'barcode_providers': listed, 'barcode_lookup': None})
	_save_off_settings(ctx, body)
	if 'label_printer_webhook' in body:
		raw = str(body.get('label_printer_webhook') or '').strip()
		if raw and (not raw.lower().startswith(('http://', 'https://')) or len(raw) > 500 or any(c.isspace() for c in raw)):
			raise GrocyError('The label printer address must look like http://192.168.1.10:8000/print')
		ctx.config.save_server_settings({'label_printer_webhook': raw or None})
	if 'shopping_auto_add_below_min' in body or 'shopping_auto_add_list_id' in body:
		_save_auto_add(ctx, body)
	return Response(status_code=204)


def _save_auto_add(ctx: Ctx, body: dict):
	current = auto_add.settings(ctx.config, ctx.db)
	enabled = body.get('shopping_auto_add_below_min', current['enabled'])
	if not isinstance(enabled, bool):
		raise GrocyError('shopping_auto_add_below_min must be true or false')
	list_id = body.get('shopping_auto_add_list_id', current['list_id'])
	if isinstance(list_id, bool) or not isinstance(list_id, int) or not StockService(ctx).shopping_list_exists(list_id):
		raise GrocyError('That shopping list does not exist')
	auto_add.save(ctx.config, enabled, list_id)
	if enabled:
		# What's already below its minimum goes on the list now, not at the next change
		StockService(ctx)._auto_add_missing()


EMAIL = re.compile(r'^[^@\s()<>]+@[^@\s()<>]+\.[^@\s()<>]+$')


def _save_off_settings(ctx: Ctx, body: dict):
	"""The Open Food Facts account and contact email. The password is stored, never returned or logged."""
	values = {}
	if 'off_user_id' in body:
		user = str(body.get('off_user_id') or '').strip()
		if user and ('@' in user or len(user) > 100 or any(c.isspace() for c in user)):
			raise GrocyError("Give the Open Food Facts username, not its email address")
		values['off_user_id'] = user or None
		if not user:
			values['off_password'] = None  # no account: nothing of it kept
	if 'off_password' in body and values.get('off_user_id', True) is not None:
		password = str(body.get('off_password') or '')
		if len(password) > 200:
			raise GrocyError('That password is too long')
		values['off_password'] = password or None
	if 'off_contact_email' in body:
		email = str(body.get('off_contact_email') or '').strip()
		if email and (len(email) > 200 or not EMAIL.match(email)):
			raise GrocyError("That doesn't look like an email address")
		values['off_contact_email'] = email or None
	if 'off_staging' in body:
		if body['off_staging'] not in (True, False, None):
			raise GrocyError('off_staging must be true or false')
		values['off_staging'] = True if body['off_staging'] else None
	if values:
		ctx.config.save_server_settings(values)


def _off_account(ctx: Ctx) -> dict:
	account = ctx.config.off_account
	return {
		'configured': account is not None,
		'user_id': account[0] if account else (ctx.config.server_settings().get('off_user_id') or None),
		'source': ctx.config.off_account_source,
		'contact_email': ctx.config.off_contact_email,
		'staging': ctx.config.off_staging,
		'server': off_contribute.server(ctx.config),
		'user_agent': ctx.config.off_user_agent,
	}


@router.get('/off', **doc(OffAccount, tag='Server settings', summary="The server's Open Food Facts account, without its password (ADMIN)", errors=(401, 403)))
def off_account(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return _off_account(ctx)


@router.post('/off/test', **doc(OffSignIn, tag='Server settings', summary='Sign in to Open Food Facts with the saved account (ADMIN)', errors=(400, 401, 403, 502)))
def off_test(request: Request, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	if ctx.config.off_account is None:
		raise GrocyError('Save an Open Food Facts username and password first')
	client = off_contribute.Client(ctx.config, getattr(request.app.state, 'off_http_client', None))
	try:
		ok = client.sign_in()
	except off_contribute.OffError as ex:
		return JSONResponse({'error_message': str(ex)}, 502)
	return {'ok': ok, 'server': client.host}


@router.post('/label-printer/test', **doc(LabelData, tag='Server settings', summary='Print a test label through the webhook (ADMIN)'))
def test_label_printer(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	if not ctx.config['LABEL_PRINTER_RUN_SERVER']:
		raise GrocyError("LABEL_PRINTER_RUN_SERVER is off, so this server doesn't send labels itself")
	data = labels.label_data(ctx.config, {
		'product': 'Basil test label',
		'grocycode': labels.grocycode('p', 0),
		'due_date': 'DD: ' + datetime.now().strftime('%Y-%m-%d'),
	})
	labels.print_now(ctx.config, data)
	return data


@router.get('/gemini', **doc(GeminiStatus, tag='Server settings', summary="Whether there's a Gemini key, and who may use it (ADMIN)", errors=(401, 403)))
def gemini_status(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return {
		'configured': bool(ctx.config.gemini_api_key),
		'hint': gemini.hint(ctx.config.gemini_api_key),
		'source': ctx.config.gemini_key_source,
		'allowed_user_ids': [r['id'] for r in ctx.db.query('SELECT id FROM users WHERE ai_allowed = 1 ORDER BY id')],
	}


@router.get('/tmdb', **doc(TmdbStatus, tag='Server settings', summary="Whether there's a TMDB key for the movies lookup (ADMIN)", errors=(401, 403)))
def tmdb_status(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return {
		'configured': bool(ctx.config.tmdb_api_key),
		'hint': gemini.hint(ctx.config.tmdb_api_key),
		'source': ctx.config.tmdb_key_source,
		'attribution': field_lookup.TMDB_ATTRIBUTION,
	}


@router.put('/users/{user_id}/ai', **doc(None, body=Allowed, status=204, tag='Users', summary="May this user use the server's Gemini key (ADMIN)", errors=(400, 401, 403, 404)))
def set_ai_allowed(user_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	if ctx.db.get('users', user_id) is None:
		raise GrocyError('User does not exist', 404)
	if not isinstance(body.get('allowed'), bool):
		raise GrocyError('allowed must be true or false')
	with ctx.db.transaction():
		ctx.db.execute('UPDATE users SET ai_allowed = ? WHERE id = ?', [int(body['allowed']), user_id])
	return Response(status_code=204)


def _module_row(ctx: Ctx, key: str, name: str, access: str) -> dict:
	row = {'key': key, 'name': name, 'access': access, 'takes_mine': module_access.takes_mine(key)}
	if key.startswith('entity:'):
		# Mine on an entity without a people field is View: the admin page says so
		row['people_fields'] = len(module_access.people_fields(ctx.db, key.split(':', 1)[1]))
	return row


def _user_modules(ctx: Ctx, user_id: int) -> dict:
	is_admin = ctx.users.is_admin(user_id)
	have = module_access.levels(ctx.db, user_id)
	# Modules the server has switched off (grocy's feature flags) aren't offered
	off = {m[0] for m in module_access.MODULES if m[2] and not ctx.config[m[2]]}
	return {
		'is_admin': is_admin,
		# Basil's apps show this user Scan alone, and the device can't change it (migration 9008)
		'scan_only': bool(ctx.db.scalar('SELECT scan_only FROM users WHERE id = ?', [user_id])),
		# A device or integration, not a person (migration 9026)
		'service': bool(ctx.db.scalar('SELECT service FROM users WHERE id = ?', [user_id])),
		'modules': [_module_row(ctx, key, name, 'manage' if is_admin else have[key])
			for key, name in module_access.all_modules(ctx.db) if key not in off],
	}


@router.get('/users/{user_id}/modules', **doc(UserModules, tag='Users', summary="A user's level for each module and custom entity (ADMIN)", errors=(401, 403, 404)))
def get_user_modules(user_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	if ctx.db.get('users', user_id) is None:
		raise GrocyError('User does not exist', 404)
	return _user_modules(ctx, user_id)


@router.put('/users/{user_id}/modules', **doc(UserModules, body=UserModulesChange, tag='Users', summary='Make them an admin or not, Scan only or not, and set levels (ADMIN)', errors=(400, 401, 403, 404)))
def set_user_modules(user_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	if ctx.db.get('users', user_id) is None:
		raise GrocyError('User does not exist', 404)
	make_admin = body.get('is_admin')
	if make_admin is not None and not isinstance(make_admin, bool):
		raise GrocyError('is_admin must be true or false')
	changes = body.get('modules') or {}
	if not isinstance(changes, dict):
		raise GrocyError('modules must be an object of module: level')
	scan_only = body.get('scan_only')
	if scan_only is not None and not isinstance(scan_only, bool):
		raise GrocyError('scan_only must be true or false')
	service = body.get('service')
	if service is not None and not isinstance(service, bool):
		raise GrocyError('service must be true or false')
	admin_id = ctx.db.scalar("SELECT id FROM permission_hierarchy WHERE name = 'ADMIN'")
	with ctx.db.transaction():
		if make_admin is False and ctx.users.is_admin(user_id):
			# The signed-in admin, or the last admin, can't be the one to go
			if user_id == (ctx.acting_by or ctx.user)['id']:
				raise GrocyError("You can't take away your own admin")
			others = ctx.db.scalar('''SELECT COUNT(DISTINCT user_id) FROM user_permissions_resolved
				WHERE permission_name = 'ADMIN' AND user_id != ?''', [user_id])
			if not others:
				raise GrocyError('Basil Server needs at least one admin')
			ctx.db.execute('DELETE FROM user_permissions WHERE user_id = ? AND permission_id = ?', [user_id, admin_id])
		elif make_admin is True and not ctx.users.is_admin(user_id):
			ctx.db.insert('user_permissions', {'user_id': user_id, 'permission_id': admin_id})
		if scan_only is not None:
			ctx.db.execute('UPDATE users SET scan_only = ? WHERE id = ?', [int(scan_only), user_id])
		if service is not None:
			ctx.db.execute('UPDATE users SET service = ? WHERE id = ?', [int(service), user_id])
		try:
			module_access.set_levels(ctx.db, user_id, changes)
		except ValueError as ex:
			raise GrocyError(str(ex))
	return _user_modules(ctx, user_id)


@router.post('/password', **doc(None, body=PasswordChange, status=204, tag='Sign-in', summary='Change your own password', errors=(400, 401)))
def change_password(request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	new = str(body.get('new_password') or '')
	if not verify_password(ctx.user.get('password'), str(body.get('current_password') or '')):
		raise GrocyError('The current password is wrong')
	if len(new) < MIN_PASSWORD_LENGTH:
		raise GrocyError(f'The new password needs at least {MIN_PASSWORD_LENGTH} characters')
	if new == DEFAULT_PASSWORD:
		raise GrocyError('Choose a password other than the default')
	with ctx.db.transaction():
		ctx.users.set_password(ctx.user_id, new)
		# Sign out everywhere else; this browser stays signed in
		sessions.delete_for_user(ctx.db, ctx.user_id, keep=request.headers.get(SESSION_HEADER))
	return Response(status_code=204)


@router.get('/api-keys', **doc(list[ApiKey], tag='API keys', summary="The caller's keys (every key for ADMIN), without their secrets", errors=(401,)))
def list_keys(ctx: Ctx = Depends(get_ctx)):
	if ctx.users.has_permission('ADMIN'):
		return apikeys.list_keys(ctx.db)
	return apikeys.list_keys(ctx.db, ctx.user_id)


@router.get('/api-keys/{key_id}/key', **doc(KeySecret, tag='API keys', summary="One key's secret (own keys, or any for ADMIN)", errors=(401, 403, 404)))
def reveal_key(key_id: int, ctx: Ctx = Depends(get_ctx)):
	row = _own_key(ctx, key_id)
	return {'id': row['id'], 'api_key': row['api_key']}


@router.get('/api-keys/{key_id}/qr', **doc(None, media='image/svg+xml', tag='API keys', summary="The key's QR code (<url>/api|<key>), which Basil's apps scan", errors=(400, 401, 403, 404)))
def key_qr(key_id: int, url: str = '', ctx: Ctx = Depends(get_ctx)):
	"""The same QR code grocy's Manage API keys page shows: `<server>/api|<key>`."""
	row = _own_key(ctx, key_id)
	url = url.strip() or ctx.config.public_url
	if not url:
		raise GrocyError('No address given, and no public address is set')
	url = _clean_url(url)
	out = io.BytesIO()
	segno.make(f"{url}/api|{row['api_key']}", error='m').save(out, kind='svg', scale=6, border=4,
		dark='#000', light='#fff', xmldecl=False, svgns=True)
	return Response(out.getvalue(), media_type='image/svg+xml', headers={'Cache-Control': 'no-store'})


@router.post('/api-keys', **doc(CreatedKey, body=NewKey, tag='API keys', summary='Make a key (for another user: ADMIN)'))
def create_key(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	user_id = body.get('user_id') or ctx.user_id
	if int(user_id) != ctx.user_id:
		ctx.require('ADMIN')
	if ctx.db.get('users', user_id) is None:
		raise GrocyError('User does not exist')
	expires = body.get('expires') or apikeys.NEVER_EXPIRES
	if not is_iso_datetime(expires):
		raise GrocyError('expires must look like YYYY-MM-DD HH:MM:SS')
	with ctx.db.transaction():
		row = apikeys.create_key(ctx.db, int(user_id), body.get('description'), expires=expires)
	return row


@router.put('/api-keys/{key_id}', **doc(ApiKey, body=KeyRename, tag='API keys', summary='Rename a key (own keys, or any for ADMIN)', errors=(400, 401, 403, 404)))
def rename_key(key_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	_own_key(ctx, key_id)
	description = apikeys.clean_description(body.get('description'))
	with ctx.db.transaction():
		apikeys.rename_key(ctx.db, key_id, description)
	return next(k for k in apikeys.list_keys(ctx.db) if k['id'] == key_id)


@router.delete('/api-keys/{key_id}', **doc(None, status=204, tag='API keys', summary='Revoke a key (own keys, or any for ADMIN)'))
def revoke_key(key_id: int, ctx: Ctx = Depends(get_ctx)):
	row = ctx.db.get('api_keys', key_id)
	if row is None:
		raise GrocyError('API key does not exist')
	if row['user_id'] != ctx.user_id:
		ctx.require('ADMIN')
	with ctx.db.transaction():
		apikeys.revoke_key(ctx.db, key_id)
	return Response(status_code=204)


# ------------------------------------------------------------------ school menu

def _school_menu(ctx: Ctx) -> dict:
	meals = ctx.db.query("SELECT id, name FROM meal_plan_sections WHERE id > 0 AND TRIM(IFNULL(name, '')) != '' ORDER BY sort_number, id")
	users = [{'id': u['id'], 'name': ' '.join(x for x in (u['first_name'], u['last_name']) if x) or u['username']}
		for u in ctx.db.query('SELECT id, username, first_name, last_name FROM users WHERE service = 0 ORDER BY id')]
	all_schools = school_menus.schools(ctx.config)
	return {'settings': all_schools[0] if all_schools else None, 'schools': all_schools, 'status': school_menus.status(ctx.config),
		'meals': meals, 'services': school_menus.services(), 'users': users}


@router.get('/school-menu', **doc(SchoolMenu, tag='School menu', summary='The school whose menu goes in the meal plan, and the menu services there are (ADMIN)', errors=(401, 403)))
def school_menu(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return _school_menu(ctx)


@router.put('/school-menu', **doc(None, body=SchoolMenuChange, status=204, tag='School menu', summary='Set the schools, which meals each one\'s menu goes in and who eats there; none clears them (ADMIN)'))
def save_school_menu(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	s = school_menus.clean_all(ctx.db, body, ctx.config)
	school_menus.keep_past_kids(ctx.db, ctx.config)
	ctx.config.save_server_settings({'school_menus': s, 'school_menu': None, **({} if s else {'school_menu_status': None})})
	if s:
		school_menus.wake()
	return Response(status_code=204)


@router.get('/school-menu/types', **doc(SchoolMenuTypes, tag='School menu', summary="The item types a school's menu uses, to choose which show (ADMIN)",
	errors=(400, 401, 403, 502), params=[
		query('service', 'mealviewer (the default), nutrislice, schoolcafe, healthepro or ical'),
		query('school', "The school as the service knows it (see PUT); the saved school without"),
		query('building', "The school's name, for SchoolCafé")]))
def school_menu_types(request: Request, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	all_schools = school_menus.schools(ctx.config)
	asked = (request.query_params.get('school') or '').strip()
	if not asked:
		if not all_schools:
			raise GrocyError('No school is set')
		saved = all_schools[0]
		return school_menus.read_types(saved, list(saved['meals']), saved['show_types'])
	service = request.query_params.get('service') or 'mealviewer'
	building = (request.query_params.get('building') or '').strip() or None
	src = school_menus.resolve(service, asked, building)
	saved = next((x for x in all_schools if x['service'] == service and x['school'] == src['school']
		and (x.get('building') or None) == (src.get('building') or None)), None)
	s = {'service': service, 'school': src['school'], 'building': src.get('building'), 'source': None if service == 'mealviewer' else src}
	return school_menus.read_types(s, list(saved['meals']) if saved else None, saved['show_types'] if saved else None)


@router.post('/school-menu/sync', **doc(SchoolMenuSynced, tag='School menu', summary='Put the next 14 days of the menu in the meal plan now (ADMIN)', errors=(400, 401, 403, 502)))
def sync_school_menu(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return school_menus.sync(ctx.config)


# ------------------------------------------------------------------ MQTT broker and devices

@router.get('/mqtt', **doc(MqttSettings, tag='Devices', summary='The MQTT broker devices use, without its password (ADMIN)', errors=(401, 403)))
def mqtt_settings(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return {'broker': mqtt.public(ctx.config)}


@router.put('/mqtt', **doc(None, body=MqttChange, status=204, tag='Devices', summary='Set the broker; an empty host clears it (ADMIN)'))
def save_mqtt(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	ctx.config.save_server_settings({'mqtt': mqtt.clean(body, mqtt.settings(ctx.config))})
	with ctx.db.transaction():
		devices.bump_all(ctx.db)  # every device gets the broker: have them refetch
	return Response(status_code=204)


@router.post('/mqtt/test', **doc(MqttTested, body=MqttChange, tag='Devices', summary='Connect to the broker with these settings, or the saved ones (ADMIN)'))
def test_mqtt(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	s = mqtt.clean(body, mqtt.settings(ctx.config)) if body.get('host') else mqtt.settings(ctx.config)
	if s is None:
		raise GrocyError('No broker is set')
	mqtt.test(s)
	return {'ok': True, 'host': s['host'], 'port': s['port']}


@router.get('/devices', **doc(list[Device], tag='Devices', summary='Paired devices and their status (ADMIN)', errors=(401, 403)))
def list_devices(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return devices.list_devices(ctx.db)


@router.post('/devices/pairing-code', **doc(PairingCode, body=PairingCodeRequest, tag='Devices', summary='A code, good for 10 minutes, to pair a device with (ADMIN)'))
def pairing_code(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	url = str(body.get('url') or '').strip() or ctx.config.public_url
	if not url:
		raise GrocyError('No address given, and no public address is set')
	url = _clean_url(url)
	code = devices.new_code(ctx.user_id, str(body.get('kind') or 'capture'))
	payload = f"basilpair:{url}/{code['code']}"
	out = io.BytesIO()
	segno.make(payload, error='m').save(out, kind='svg', scale=6, border=4, dark='#000', light='#fff',
		xmldecl=False, svgns=True)
	return {**code, 'url': url, 'payload': payload, 'qr_svg': out.getvalue().decode()}


@router.put('/devices/{device_id}', **doc(Device, body=DeviceChange, tag='Devices', summary='Change a device (ADMIN)', errors=(400, 401, 403, 404)))
def update_device(device_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	with ctx.db.transaction():
		return devices.update(ctx.db, device_id, body)


@router.delete('/devices/{device_id}', **doc(None, status=204, tag='Devices', summary='Remove a device and revoke its key (ADMIN)', errors=(401, 403, 404)))
def remove_device(device_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	with ctx.db.transaction():
		if not devices.remove(ctx.db, device_id):
			raise GrocyError('Device does not exist', 404)
	return Response(status_code=204)


# ------------------------------------------------------------------ import from grocy

def _grocy_source(request: Request, body: dict) -> grocy_import.GrocySource:
	try:
		# Tests point this at another server instead of the network
		return grocy_import.GrocySource(body.get('url'), body.get('api_key'),
			client=getattr(request.app.state, 'grocy_http_client', None))
	except grocy_import.ImportFailed as ex:
		raise GrocyError(str(ex)) from ex


@router.post('/grocy-import/check', **doc(ImportCheck, body=GrocySource, tag='Import from Grocy', summary='What an import from a grocy server would copy (ADMIN)'))
def grocy_import_check(request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	source = _grocy_source(request, body)
	try:
		return grocy_import.check(source, ctx.config)
	except grocy_import.ImportFailed as ex:
		raise GrocyError(str(ex)) from ex
	finally:
		source.close()


@router.post('/grocy-import', **doc(ImportJob, body=GrocySource, status=202, tag='Import from Grocy', summary="Replace everything with grocy's data, in the background (ADMIN)"))
def grocy_import_start(request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	source = _grocy_source(request, body)
	try:
		grocy_import.check(source, ctx.config)  # fail fast, before anything starts
		return grocy_import.start(ctx.config, source, dict(ctx.user)).as_dict()
	except grocy_import.ImportFailed as ex:
		source.close()
		raise GrocyError(str(ex)) from ex


@router.get('/grocy-import', **doc(ImportJob, tag='Import from Grocy', summary="How the import's going (ADMIN)", errors=(401, 403)))
def grocy_import_status(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return grocy_import.current_job().as_dict()


# ------------------------------------------------------------------ database metrics

# The tables counted on the admin page, in the order it shows them
METRIC_TABLES = (
	'products', 'product_barcodes', 'stock', 'stock_log', 'locations', 'shopping_list', 'recipes', 'meal_plan',
	'chores', 'chores_log', 'userfields', 'userfield_values', 'userentities',
	'userobjects', 'users', 'api_keys',
)


def _stamp(seconds: float) -> str:
	return datetime.fromtimestamp(seconds).strftime('%Y-%m-%d %H:%M:%S')


def _tree_size(path) -> tuple[int, int]:
	"""(bytes, files) under a folder."""
	size = files = 0
	for root, _, names in os.walk(path):
		for name in names:
			try:
				size += os.path.getsize(os.path.join(root, name))
				files += 1
			except OSError:
				pass
	return size, files


@router.get('/database', **doc(DatabaseMetrics, tag='Database', summary='Database and storage sizes, row counts, backups and disk space (ADMIN)', errors=(401, 403)))
def database_metrics(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	config, db = ctx.config, ctx.db

	db_file = config.db_path
	# With WAL, recent changes sit in grocy.db-wal until a checkpoint
	files = [db_file] + [db_file.with_name(db_file.name + s) for s in ('-wal', '-shm')]
	size = sum(f.stat().st_size for f in files if f.exists())
	page_size = db.scalar('PRAGMA page_size')
	migrations = [r['migration'] for r in db.query('SELECT migration FROM migrations ORDER BY migration')]

	groups = {}
	storage = config.storage_path
	if storage.is_dir():
		for entry in sorted(storage.iterdir()):
			if entry.is_dir():
				g_size, g_files = _tree_size(entry)
				groups[entry.name] = {'size': g_size, 'files': g_files}

	saved = [{k: b[k] for k in ('name', 'created', 'size')} for b in backups.saved(config)]

	disk = shutil.disk_usage(config.data_dir)
	return {
		'database': {
			'size': size,
			'free': db.scalar('PRAGMA freelist_count') * page_size,
			'changed': _stamp(max(f.stat().st_mtime for f in files if f.exists())),
			'journal_mode': db.scalar('PRAGMA journal_mode'),
			'sqlite_version': db.scalar('SELECT sqlite_version()'),
			'migrations': len(migrations),
			'latest_migration': migrations[-1] if migrations else None,
		},
		'storage': {
			'size': sum(g['size'] for g in groups.values()),
			'files': sum(g['files'] for g in groups.values()),
			'groups': groups,
		},
		'tables': {t: db.scalar(f'SELECT COUNT(*) FROM {t}') for t in METRIC_TABLES},
		'backups': saved,
		'disk': {'free': disk.free, 'total': disk.total},
	}
