"""The admin page at /: sign in, see the server's status, manage API keys and users. The database
viewer at /database, which the admin page opens in its own tab.

It is one static file that talks to the API with relative URLs, so it works both at the
server's own address and behind Home Assistant's ingress path. A client that asks for JSON
at / still gets the server's name and version.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse

from ..config import VERSION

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
