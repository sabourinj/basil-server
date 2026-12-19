"""The server's Gemini key, shared with Basil's apps without handing it to them.

Clients call /api/basil/gemini/v1beta/... instead of Google's
https://generativelanguage.googleapis.com/v1beta/..., with their usual GROCY-API-KEY. This passes
the request on with the server's key and returns Google's answer as it is. Only the calls Basil makes
get through (listing models, generateContent), so the route can't be used to reach anything else.
Request bodies, which can hold photos, are never logged.
"""

from __future__ import annotations

import re

import httpx

GOOGLE = 'https://generativelanguage.googleapis.com'
TIMEOUT_SECONDS = 180  # making a picture can take a minute or more

# (method, path after /api/basil/gemini/)
ALLOWED = (
	('GET', re.compile(r'v1beta/models')),
	('POST', re.compile(r'v1beta/models/[A-Za-z0-9._-]+:generateContent')),
)
# What a client may pass on in the query string; above all not `key`
QUERY = ('pageSize', 'pageToken')

KEY_PATTERN = re.compile(r'[A-Za-z0-9_-]{20,200}')


def valid_key(key: str) -> bool:
	return bool(KEY_PATTERN.fullmatch(key))


def hint(key: str | None) -> str | None:
	"""The end of a key, enough to tell which one it is."""
	return '…' + key[-4:] if key else None


def allowed(method: str, path: str) -> bool:
	return any(m == method and p.fullmatch(path) for m, p in ALLOWED)


def user_allowed(db, user_id: int) -> bool:
	return bool(db.scalar('SELECT ai_allowed FROM users WHERE id = ?', [user_id]))


def available(ctx) -> bool:
	"""Whether this user can use the server's Gemini: a key is set and they're allowed."""
	return bool(ctx.config.gemini_api_key) and user_allowed(ctx.db, ctx.user_id)


def error(status: int, message: str, reason: str) -> dict:
	"""An error shaped like Google's, so clients show it the way they show Gemini's own."""
	return {'error': {'code': status, 'message': message, 'status': reason}}


def forward(client: httpx.Client | None, key: str, method: str, path: str, params: dict, body: bytes | None) -> httpx.Response:
	"""Sends the request to Google with the key. Raises httpx.HTTPError when Google can't be reached."""
	own = client is None
	client = client or httpx.Client(timeout=TIMEOUT_SECONDS)
	try:
		return client.request(method, f'{GOOGLE}/{path}', params={k: v for k, v in params.items() if k in QUERY},
			content=body, headers={'x-goog-api-key': key, 'Content-Type': 'application/json'})
	finally:
		if own:
			client.close()
