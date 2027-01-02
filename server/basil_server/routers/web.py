"""The admin page at /: sign in, see the server's status, manage API keys and users. The database
viewer at /database, which the admin page opens in its own tab. A shared recipe at /share/{token}, for anyone with
the link (services/recipe_shares.py).

It is one static file that talks to the API with relative URLs, so it works both at the
server's own address and behind Home Assistant's ingress path. A client that asks for JSON
at / still gets the server's name and version.
"""

from __future__ import annotations

import io
from pathlib import Path

import segno
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse

from ..config import VERSION
from ..db import Database
from ..services import recipe_shares

WEB_DIR = Path(__file__).resolve().parent.parent / 'web'

router = APIRouter(include_in_schema=False)


@router.get('/')
def index(request: Request):
	if 'text/html' not in request.headers.get('accept', ''):
		return {'name': 'basil-server', 'version': VERSION, 'api': '/api', 'specification': '/api/openapi/specification'}
	return _page('index.html')


@router.get('/database')
def database():
	"""The database viewer, which the admin page opens in its own tab. One path segment, like /, so its
	relative URLs (api/..., logo.png) work at the server's own address and behind ingress alike."""
	return _page('database.html')


def _page(name: str) -> FileResponse:
	return FileResponse(WEB_DIR / name, media_type='text/html; charset=utf-8', headers={
		'Cache-Control': 'no-cache',
		'X-Frame-Options': 'SAMEORIGIN',
		'Referrer-Policy': 'no-referrer',
	})


FONTS = {'PlusJakartaSans.ttf', 'JetBrainsMono.ttf'}  # basil-web's fonts, SIL OFL


@router.get('/assets/fonts/{name}')
def font(name: str):
	if name not in FONTS:
		raise HTTPException(404)
	return FileResponse(WEB_DIR / 'assets' / 'fonts' / name, media_type='font/ttf',
		headers={'Cache-Control': 'max-age=604800'})


@router.get('/logo.png')
def logo():
	return FileResponse(WEB_DIR / 'logo.png', media_type='image/png', headers={'Cache-Control': 'max-age=86400'})


# What the public page loads besides the API sits under /share/ too, so a proxy (Cloudflare Access, say) can let
# /share and /api through without a sign-in and keep the rest of the server behind one. Two path segments, so
# none of them is ever read as a share's token.
SHARE_ASSETS = {
	'logo.png': (WEB_DIR / 'logo.png', 'image/png'),
	'PlusJakartaSans.ttf': (WEB_DIR / 'assets' / 'fonts' / 'PlusJakartaSans.ttf', 'font/ttf'),
}


@router.get('/share/assets/{name}')
def share_asset(name: str):
	if name not in SHARE_ASSETS:
		raise HTTPException(404)
	path, media_type = SHARE_ASSETS[name]
	return FileResponse(path, media_type=media_type, headers={'Cache-Control': 'max-age=604800'})


def _shared(request: Request, token: str) -> bool:
	db = Database(request.app.state.config.db_path)
	try:
		return recipe_shares.recipe_for(db, token) is not None
	finally:
		db.close()


@router.get('/share/{token}/qr.svg')
def shared_recipe_qr(token: str, request: Request):
	"""The printed page's QR code, back to the share: the server's public address when it has one, else the
	address the page was asked for. Only for a share that exists, so it can't make QR codes of anything else."""
	if not _shared(request, token):
		raise HTTPException(404)
	base = (request.app.state.config.public_url or '').rstrip('/')
	if not base:
		proto = request.headers.get('x-forwarded-proto') or request.url.scheme
		host = request.headers.get('x-forwarded-host') or request.headers.get('host') or request.url.netloc
		base = f'{proto}://{host}'
	out = io.BytesIO()
	segno.make(base + recipe_shares.PAGE + token, error='m').save(out, kind='svg', scale=4, border=2, dark='#422939',
		light='#fff', xmldecl=False, svgns=True)
	return Response(out.getvalue(), media_type='image/svg+xml', headers={'Cache-Control': 'no-cache', 'X-Robots-Tag': 'noindex'})


@router.get('/share/{token}')
def shared_recipe(token: str, request: Request):
	"""A recipe shared as a public link (services/recipe_shares.py): its card and cooking mode, for anyone with
	the link, no sign-in. The page reads the recipe from /api/basil/shared/{token}; a link that isn't (or is no
	longer) a share still gets the page, which says so, with 404."""
	shared = _shared(request, token)
	return FileResponse(WEB_DIR / 'share.html', status_code=200 if shared else 404, media_type='text/html; charset=utf-8', headers={
		'Cache-Control': 'no-cache',
		'X-Frame-Options': 'SAMEORIGIN',
		# The token is in the address: never send it on to the sites the page links to
		'Referrer-Policy': 'no-referrer',
		'X-Robots-Tag': 'noindex',
	})
