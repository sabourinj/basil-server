"""/mcp: the household as tools for an AI assistant, over the Model Context Protocol (modelcontextprotocol.io).

The Streamable HTTP transport, stateless and tools only: each POST carries one JSON-RPC message (or, from older
clients, a batch) and gets its answer back as JSON. There's no server-to-client stream (GET is 405) and no
session id. The tools are in services/mcp_tools.py.

It signs in like the grocy API: an API key in the GROCY-API-KEY header, or as `Authorization: Bearer <key>`,
which is the header MCP clients know how to send. The tools then act as that key's user, with their module
levels, and Activity names the key ("Claude", say) as how they were connected.
"""

from __future__ import annotations

import json
import logging
from urllib.parse import urlsplit

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from ..config import VERSION
from ..context import Ctx
from ..db import Database
from ..deps import API_KEY_HEADER, authenticate
from ..errors import GrocyError
from ..services import mcp_tools
from ..services.apikeys import user_for_key

log = logging.getLogger('basil_server')

router = APIRouter()

# Newest first; the first is offered to a client asking for one this server doesn't know
PROTOCOL_VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')

INSTRUCTIONS = (
	"Basil keeps this household's food and chores: what's in stock and where, the shopping lists, the meal plan, "
	'recipes, and who does which chore. Tools take names, not only ids. Those that read take part of a name; '
	'those that change things want a whole name or an id, and when a name could mean several they list them '
	'with their ids to pick from. Amounts are in each '
	"product's stock unit. A tool that changes stock gives a transaction_id that undo_stock_change takes back. "
	"Changes are made as the person this API key belongs to, with what they're allowed to do in Basil."
)

# JSON-RPC's error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603


class RpcError(Exception):
	def __init__(self, code: int, message: str):
		super().__init__(message)
		self.code, self.message = code, message


def _error(id_, code: int, message: str) -> dict:
	return {'jsonrpc': '2.0', 'id': id_, 'error': {'code': code, 'message': message}}


def _bearer(request: Request) -> str | None:
	value = request.headers.get('authorization') or ''
	scheme, _, token = value.partition(' ')
	return token.strip() or None if scheme.lower() == 'bearer' else None


def _origin_ok(request: Request) -> bool:
	"""MCP asks servers to refuse other sites' pages (DNS rebinding): a browser's Origin must be this server."""
	origin = request.headers.get('origin')
	if not origin or origin == 'null':
		return not origin
	return urlsplit(origin).netloc.lower() == (request.headers.get('host') or '').lower()


def _open_ctx(request: Request, db: Database) -> Ctx | None:
	config = request.app.state.config
	token = _bearer(request)
	if token and not request.headers.get(API_KEY_HEADER) and not config['DISABLE_AUTH']:
		user, method, key = user_for_key(db, token), 'key', token
	else:
		user, method = authenticate(request, db)
		key = (request.headers.get(API_KEY_HEADER) or request.query_params.get(API_KEY_HEADER)) if method == 'key' else None
	if user is None:
		return None
	return Ctx(db=db, config=config, user=user, auth=method, key=key)


def _call_tool(ctx: Ctx, params: dict) -> dict:
	name = params.get('name')
	arguments = params.get('arguments') or {}
	if not isinstance(name, str) or name not in mcp_tools.TOOLS:
		raise RpcError(INVALID_PARAMS, f'Unknown tool: {name}')
	if not isinstance(arguments, dict):
		raise RpcError(INVALID_PARAMS, 'arguments must be an object')
	try:
		result = mcp_tools.call(ctx, name, arguments)
	except (mcp_tools.ToolError, GrocyError) as e:
		return {'content': [{'type': 'text', 'text': getattr(e, 'message', None) or str(e)}], 'isError': True}
	text = json.dumps(result, ensure_ascii=False, default=str)
	return {'content': [{'type': 'text', 'text': text}], 'structuredContent': result, 'isError': False}


def _answer(ctx: Ctx, message) -> dict | None:
	"""The answer to one JSON-RPC message, or None for a notification or a response."""
	if not isinstance(message, dict) or message.get('jsonrpc') != '2.0':
		return _error(None, INVALID_REQUEST, 'Not a JSON-RPC 2.0 message')
	if 'method' not in message:
		return None  # a response to something we asked: we ask nothing
	id_ = message.get('id')
	if 'id' not in message:
		return None  # notifications/initialized, notifications/cancelled...
	method, params = message['method'], message.get('params') or {}
	if not isinstance(params, dict):
		return _error(id_, INVALID_PARAMS, 'params must be an object')
	try:
		if method == 'initialize':
			asked = params.get('protocolVersion')
			result = {
				'protocolVersion': asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
				'capabilities': {'tools': {'listChanged': False}},
				'serverInfo': {'name': 'basil-server', 'title': 'Basil', 'version': VERSION},
				'instructions': INSTRUCTIONS,
			}
		elif method == 'ping':
			result = {}
		elif method == 'tools/list':
			result = {'tools': [t.schema() for t in mcp_tools.TOOLS.values()]}
		elif method == 'tools/call':
			result = _call_tool(ctx, params)
		else:
			raise RpcError(METHOD_NOT_FOUND, f'Method not found: {method}')
	except RpcError as e:
		return _error(id_, e.code, e.message)
	except Exception as e:  # noqa: BLE001 - the client gets an error, not a dropped connection
		log.exception('MCP %s failed', method)
		return _error(id_, INTERNAL_ERROR, str(e) or e.__class__.__name__)
	return {'jsonrpc': '2.0', 'id': id_, 'result': result}


def _handle(request: Request, payload):
	db = Database(request.app.state.config.db_path)
	try:
		ctx = _open_ctx(request, db)
		if ctx is None:
			return JSONResponse({'error_message': 'Unauthorized: send an API key as "Authorization: Bearer <key>"'}, status_code=401,
				headers={'WWW-Authenticate': 'Bearer realm="basil-server"'})
		if isinstance(payload, list):
			if not payload:
				return JSONResponse(_error(None, INVALID_REQUEST, 'An empty batch'), status_code=400)
			answers = [a for a in (_answer(ctx, m) for m in payload) if a is not None]
			return JSONResponse(answers) if answers else Response(status_code=202)
		answer = _answer(ctx, payload)
		return JSONResponse(answer) if answer is not None else Response(status_code=202)
	finally:
		db.close()


@router.post('/mcp', include_in_schema=False)
async def mcp_post(request: Request):
	if not _origin_ok(request):
		return JSONResponse({'error_message': 'Requests from other sites are refused'}, status_code=403)
	version = request.headers.get('mcp-protocol-version')
	if version and version not in PROTOCOL_VERSIONS:
		return JSONResponse(_error(None, INVALID_REQUEST, f'Unsupported MCP-Protocol-Version: {version}'), status_code=400)
	try:
		payload = json.loads(await request.body())
	except ValueError:
		return JSONResponse(_error(None, PARSE_ERROR, 'The body is not JSON'), status_code=400)
	return await run_in_threadpool(_handle, request, payload)


@router.api_route('/mcp', methods=['GET', 'DELETE'], include_in_schema=False)
def mcp_other():
	# No server-to-client stream and no sessions to end
	return Response(status_code=405, headers={'Allow': 'POST'})
