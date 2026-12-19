"""Sign-in and API key management for the admin page. Not part of grocy's API: grocy does
these in its own web UI, so this server adds the routes (and `basil-server keys ...`).

	POST   /api/admin/login               {"username", "password"} -> {"token"}: send it as BASIL-SESSION
	POST   /api/admin/logout              ends the session in BASIL-SESSION
	GET    /api/admin/me                  who is signed in, how, and whether they still have the default password
	POST   /api/admin/password            {"current_password", "new_password"}: change your own password
	GET    /api/admin/api-keys            the caller's keys (all keys for ADMIN), without the secret
	GET    /api/admin/api-keys/{id}/key   one key's secret (own keys, or any key for ADMIN)
	GET    /api/admin/api-keys/{id}/qr?url=http://host:9283
	                                      grocy's key QR code (`<url>/api|<key>`, as an SVG), which Basil scans;
	                                      without url, it uses the public address
	PUT    /api/admin/settings            {"public_url": "https://basil.example.org"} (ADMIN; "" clears it)
	POST   /api/admin/grocy-import/check  {"url", "api_key"}: what an import from grocy would copy (ADMIN)
	POST   /api/admin/grocy-import        {"url", "api_key"}: replace everything with grocy's data, in the background (ADMIN)
	GET    /api/admin/grocy-import        how that's going (ADMIN)
	POST   /api/admin/api-keys            {"description": "...", "user_id": 2?, "expires": "..."?} -> the new key
	DELETE /api/admin/api-keys/{id}       revoke (own keys, or any key for ADMIN)
"""

from __future__ import annotations

import io
import os
import socket
import time

import segno
from fastapi import APIRouter, Depends, Request, Response

from ..config import GROCY_API_VERSION, VERSION
from ..context import Ctx
from ..db import Database
from ..deps import SESSION_HEADER, get_ctx, json_body
from ..errors import GrocyError
from ..services import apikeys, grocy_import, sessions
from ..services.common import is_iso_datetime
from ..services.users import verify_password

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


@router.post('/login')
def login(request: Request, body: dict = Depends(json_body)):
	username = str(body.get('username') or '').strip()
	password = str(body.get('password') or '')
	db = Database(request.app.state.config.db_path)
	try:
		user = db.one('SELECT * FROM users WHERE username = ?', [username]) if username else None
		if user is None or not verify_password(user.get('password'), password):
			time.sleep(1)  # slows down guessing
			raise GrocyError('Wrong username or password', 401)
		with db.transaction():
			token = sessions.create(db, user['id'], request.headers.get('user-agent'))
		return {'token': token, 'user': _public_user(user)}
	finally:
		db.close()


@router.post('/logout', status_code=204)
def logout(request: Request):
	db = Database(request.app.state.config.db_path)
	try:
		with db.transaction():
			sessions.delete(db, request.headers.get(SESSION_HEADER))
	finally:
		db.close()
	return Response(status_code=204)


@router.get('/me')
def me(request: Request, ctx: Ctx = Depends(get_ctx)):
	https = getattr(request.app.state, 'https', None)
	return {
		'https': {'port': https['port'], 'names': https['tls'].names, 'expires': https['tls'].not_after} if https else None,
		'user': _public_user(ctx.user),
		'auth': ctx.auth,
		'is_admin': ctx.users.has_permission('ADMIN'),
		'default_password': verify_password(ctx.user.get('password'), DEFAULT_PASSWORD),
		'server_version': VERSION,
		'grocy_api_version': GROCY_API_VERSION['Version'],
		# Running as a Home Assistant app: other apps reach it by its container's hostname
		'home_assistant': {'hostname': socket.gethostname()} if os.environ.get('SUPERVISOR_TOKEN') else None,
		'lan_address': _lan_address(),
		'public_url': ctx.config.public_url,
	}


@router.put('/settings', status_code=204)
def save_settings(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	if 'public_url' in body:
		raw = body.get('public_url')
		ctx.config.save_server_settings({'public_url': _clean_url(raw) if (raw or '').strip() else None})
	return Response(status_code=204)


@router.post('/password', status_code=204)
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


@router.get('/api-keys')
def list_keys(ctx: Ctx = Depends(get_ctx)):
	if ctx.users.has_permission('ADMIN'):
		return apikeys.list_keys(ctx.db)
	return apikeys.list_keys(ctx.db, ctx.user_id)


@router.get('/api-keys/{key_id}/key')
def reveal_key(key_id: int, ctx: Ctx = Depends(get_ctx)):
	row = _own_key(ctx, key_id)
	return {'id': row['id'], 'api_key': row['api_key']}


@router.get('/api-keys/{key_id}/qr')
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


@router.post('/api-keys')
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


@router.delete('/api-keys/{key_id}', status_code=204)
def revoke_key(key_id: int, ctx: Ctx = Depends(get_ctx)):
	row = ctx.db.get('api_keys', key_id)
	if row is None:
		raise GrocyError('API key does not exist')
	if row['user_id'] != ctx.user_id:
		ctx.require('ADMIN')
	with ctx.db.transaction():
		apikeys.revoke_key(ctx.db, key_id)
	return Response(status_code=204)


# ------------------------------------------------------------------ import from grocy

def _grocy_source(request: Request, body: dict) -> grocy_import.GrocySource:
	try:
		# Tests point this at another server instead of the network
		return grocy_import.GrocySource(body.get('url'), body.get('api_key'),
			client=getattr(request.app.state, 'grocy_http_client', None))
	except grocy_import.ImportFailed as ex:
		raise GrocyError(str(ex)) from ex


@router.post('/grocy-import/check')
def grocy_import_check(request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	source = _grocy_source(request, body)
	try:
		return grocy_import.check(source, ctx.config)
	except grocy_import.ImportFailed as ex:
		raise GrocyError(str(ex)) from ex
	finally:
		source.close()


@router.post('/grocy-import', status_code=202)
def grocy_import_start(request: Request, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	source = _grocy_source(request, body)
	try:
		grocy_import.check(source, ctx.config)  # fail fast, before anything starts
		return grocy_import.start(ctx.config, source, dict(ctx.user)).as_dict()
	except grocy_import.ImportFailed as ex:
		source.close()
		raise GrocyError(str(ex)) from ex


@router.get('/grocy-import')
def grocy_import_status(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return grocy_import.current_job().as_dict()
