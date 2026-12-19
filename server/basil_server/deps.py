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

API_KEY_HEADER = 'GROCY-API-KEY'
# The admin page signs in with a username and password and sends the session token it
# gets back in this header (never a cookie, so other sites can't make requests with it).
SESSION_HEADER = 'BASIL-SESSION'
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
	user = db.one('SELECT * FROM users WHERE username = ?', [name]) if name else None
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


def get_ctx(request: Request):
	config = request.app.state.config
	db = Database(config.db_path)
	try:
		user, method = authenticate(request, db)
		if user is None:
			raise GrocyError('Unauthorized', 401)
		yield Ctx(db=db, config=config, user=user, auth=method)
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
