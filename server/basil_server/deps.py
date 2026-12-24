"""Request dependencies: authentication and JSON bodies."""

from __future__ import annotations

import json
import os

from fastapi import Request

from .context import Ctx
from .db import Database
from .errors import GrocyError
from .services import sessions
from .services.apikeys import user_for_key
from .services import module_access
from .services.users import UsersService, find_by_username

API_KEY_HEADER = 'GROCY-API-KEY'
# The admin page signs in with a username and password and sends the session token it
# gets back in this header (never a cookie, so other sites can't make requests with it).
SESSION_HEADER = 'BASIL-SESSION'
# An admin acting as another user sends that user's id in this header. Every request is then
# that user's: their permissions, their settings, and their name on what is booked.
ACT_AS_HEADER = 'BASIL-ACT-AS'
# Home Assistant's ingress proxy. Requests through it come from this address, already
# signed in to Home Assistant, so they are let in as the first (admin) user.
HA_INGRESS_PROXY = '172.30.32.2'


def ingress_user(request: Request, db: Database) -> dict | None:
	"""The user for a request that came through Home Assistant's ingress, if this is one."""
	if not os.environ.get('SUPERVISOR_TOKEN') or not request.headers.get('X-Ingress-Path'):
		return None
	if request.client is None or request.client.host != HA_INGRESS_PROXY:
		return None
	name = request.headers.get('X-Remote-User-Name')
	user = find_by_username(db, name)
	return user or db.one('SELECT * FROM users ORDER BY id LIMIT 1')


def authenticate(request: Request, db: Database) -> tuple[dict | None, str]:
	"""Who is calling, and how: 'key', 'session', 'ingress' or 'disabled'."""
	config = request.app.state.config
	if config['DISABLE_AUTH']:
		return db.get('users', 1) or db.one('SELECT * FROM users ORDER BY id LIMIT 1'), 'disabled'
	key = request.headers.get(API_KEY_HEADER) or request.query_params.get(API_KEY_HEADER)
	if key:
		return user_for_key(db, key), 'key'
	token = request.headers.get(SESSION_HEADER)
	if token:
		return sessions.user_for_token(db, token), 'session'
	user = ingress_user(request, db)
	return user, 'ingress'


def _check_module_read(ctx: Ctx, request: Request):
	"""A grocy route that reads one module (/stock, /chores...) needs View on it. Writes are checked
	where they happen, from grocy's action permissions (UsersService.has_permission)."""
	if request.method not in ('GET', 'HEAD'):
		return
	path = request.url.path
	if path.startswith('/api/'):
		path = path[len('/api'):]
	for prefix, module in module_access.READ_PATHS:
		if path == prefix or path.startswith(prefix + '/'):
			if module:
				ctx.require_module(module, 'view')
			return


def get_ctx(request: Request):
	config = request.app.state.config
	db = Database(config.db_path)
	try:
		user, method = authenticate(request, db)
		if user is None:
			raise GrocyError('Unauthorized', 401)
		acting_by = None
		act_as = (request.headers.get(ACT_AS_HEADER) or '').strip()
		if act_as:
			if not UsersService(db, config, user['id']).has_permission('ADMIN'):
				raise GrocyError('Only an admin can act as another user', 403)
			target = db.get('users', int(act_as)) if act_as.isdigit() else None
			if target is None:
				raise GrocyError('The user to act as does not exist', 400)
			acting_by, user = user, target
		key = (request.headers.get(API_KEY_HEADER) or request.query_params.get(API_KEY_HEADER)) if method == 'key' else None
		ctx = Ctx(db=db, config=config, user=user, auth=method, acting_by=acting_by, key=key)
		_check_module_read(ctx, request)
		yield ctx
	finally:
		db.close()


async def json_body(request: Request) -> dict:
	raw = await request.body()
	if not raw.strip():
		return {}
	content_type = request.headers.get('content-type', '')
	if not content_type.lower().startswith('application/json'):
		raise GrocyError('Bad Content-Type')
	try:
		body = json.loads(raw)
	except ValueError:
		raise GrocyError('Request body could not be parsed (probably invalid JSON format or missing/wrong Content-Type header)')
	if not isinstance(body, dict):
		raise GrocyError('Request body could not be parsed (probably invalid JSON format or missing/wrong Content-Type header)')
	return body
