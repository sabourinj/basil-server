"""basil-server's own API for Basil's apps, apart from grocy's. A client finds out what's here from
`server.features` in /api/system/info (grocy has no `server` object) and hides what isn't listed.

	GET  /api/basil/gemini/v1beta/models?pageSize=...            Gemini's model list, with the server's key
	POST /api/basil/gemini/v1beta/models/{model}:generateContent  a Gemini request, with the server's key
	                                                              (feature "gemini"; see services/gemini.py)
"""

from __future__ import annotations

import logging

import httpx
from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse, Response

from ..context import Ctx
from ..deps import get_ctx
from ..services import gemini

log = logging.getLogger('basil_server')

router = APIRouter(prefix='/basil')

MAX_BODY = 20 * 1024 * 1024  # a few photos, base64-encoded


async def raw_body(request: Request) -> bytes:
	return await request.body()


@router.api_route('/gemini/{path:path}', methods=['GET', 'POST'])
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
