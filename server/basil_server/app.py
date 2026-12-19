"""The FastAPI application: grocy's REST API under /api."""

from __future__ import annotations

import logging
import os
import sqlite3

from fastapi import APIRouter, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import VERSION, Config
from .db import Database, migrate
from .errors import GrocyError
from .routers import admin, files, objects, recipes_tasks, stock, system, users, web
from .services import apikeys

log = logging.getLogger('basil_server')

# Parts of grocy's API this server doesn't have yet. They answer 501 rather than 404 so a
# client can tell "not implemented" from "wrong URL".
NOT_IMPLEMENTED = [
	('GET', '/chores'), ('GET', '/chores/{p1}'), ('POST', '/chores/{p1}/execute'),
	('POST', '/chores/executions/{p1}/undo'), ('POST', '/chores/executions/calculate-next-assignments'),
	('GET', '/chores/{p1}/printlabel'), ('POST', '/chores/{p1}/merge/{p2}'),
	('GET', '/batteries'), ('GET', '/batteries/{p1}'), ('POST', '/batteries/{p1}/charge'),
	('POST', '/batteries/charge-cycles/{p1}/undo'), ('GET', '/batteries/{p1}/printlabel'),
	('GET', '/calendar/ical'), ('GET', '/calendar/ical/sharing-link'),
	('GET', '/print/shoppinglist/thermal'),
]


def _not_implemented():
	raise GrocyError('Not implemented in basil-server', 501)


def bootstrap(config: Config):
	"""Migrates the database and makes sure there is a way in: an API key."""
	applied = migrate(config)
	if applied:
		log.info('Applied %d database migrations', applied)

	db = Database(config.db_path)
	try:
		admin_id = db.scalar('SELECT id FROM users ORDER BY id LIMIT 1')
		env_key = os.environ.get('BASIL_API_KEY', '').strip()
		if env_key:
			user_id = int(os.environ.get('BASIL_API_KEY_USER_ID', admin_id))
			if apikeys.ensure_key(db, env_key, user_id, 'From BASIL_API_KEY'):
				log.info('Added the API key from BASIL_API_KEY for user %s', user_id)
		elif db.scalar("SELECT COUNT(*) FROM api_keys WHERE key_type = 'default'") == 0:
			row = apikeys.create_key(db, admin_id, 'Initial key')
			key_file = config.data_dir / 'initial-api-key.txt'
			key_file.write_text(row['api_key'] + '\n')
			os.chmod(key_file, 0o600)
			log.warning('No API keys existed, so one was created: %s (also saved in %s)', row['api_key'], key_file)
	finally:
		db.close()


def create_app(config: Config | None = None, run_bootstrap: bool = True) -> FastAPI:
	config = config or Config()
	if run_bootstrap:
		bootstrap(config)

	app = FastAPI(title='basil-server', version=VERSION, docs_url=None, redoc_url=None, openapi_url=None)
	app.state.config = config
	app.state.https = None  # set by serving.run when HTTPS is on

	api = APIRouter(prefix='/api')
	for r in (system.router, objects.router, files.router, users.router, stock.router, recipes_tasks.router, admin.router):
		api.include_router(r)
	for method, path in NOT_IMPLEMENTED:
		api.add_api_route(path, _not_implemented, methods=[method], include_in_schema=False)
	app.include_router(api)
	app.include_router(web.router)

	@app.middleware('http')
	async def cors(request: Request, call_next):
		if request.method == 'OPTIONS' and request.url.path.startswith('/api/'):
			response = Response(status_code=204)
			response.headers['Access-Control-Allow-Methods'] = 'GET, POST, PUT, DELETE, OPTIONS'
			response.headers['Access-Control-Allow-Headers'] = '*'
		else:
			response = await call_next(request)
		response.headers['Access-Control-Allow-Origin'] = '*'
		return response

	def error(message: str, status: int):
		if status == 204:
			return Response(status_code=204)
		return JSONResponse({'error_message': message}, status_code=status)

	@app.exception_handler(GrocyError)
	async def grocy_error(request: Request, ex: GrocyError):
		return error(ex.message, ex.status)

	@app.exception_handler(sqlite3.Error)
	async def sqlite_error(request: Request, ex: sqlite3.Error):
		# grocy reports database errors from its endpoints as 400s with the message
		return error(str(ex), 400)

	@app.exception_handler(RequestValidationError)
	async def validation_error(request: Request, ex: RequestValidationError):
		parts = []
		for e in ex.errors():
			loc = '.'.join(str(x) for x in e.get('loc', []) if x not in ('path', 'query', 'body'))
			parts.append(f"{loc}: {e.get('msg')}" if loc else str(e.get('msg')))
		return error('; '.join(parts) or 'Invalid request', 400)

	@app.exception_handler(StarletteHTTPException)
	async def http_error(request: Request, ex: StarletteHTTPException):
		return error(str(ex.detail), ex.status_code)

	@app.exception_handler(Exception)
	async def unhandled(request: Request, ex: Exception):
		log.exception('Unhandled error on %s %s', request.method, request.url.path)
		return error(str(ex) or ex.__class__.__name__, 500)

	return app
