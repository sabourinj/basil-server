"""Dashboard insights (feature "dashboard_insights"): Gemini reads one dashboard section's figures and writes
a few short sentences about them, with the server's key, so Basil Web and Basil for Android show the same words.

The figures are the ones services/dashboard.py works out for the caller, so a section they can't view is never
sent. For stock, Gemini also gets what the tiles don't show, product by product (services/dashboard_details.py:
prices, stores, what's on hand), so it can say something new rather than read the screen back. Google gets only
numbers and names (products, groups, stores, people), never the API key or anything else from the database.

Each insight is {"tone": "good" | "bad" | "neutral", "text": "..."}. Answers are kept in memory for a few hours,
keyed by the figures sent, so opening the dashboard again costs nothing until something changes; refresh asks
Gemini again anyway.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import threading
import time

import httpx

from ..errors import GrocyError
from . import dashboard, dashboard_details, gemini

MODEL = 'gemini-flash-latest'
MOST = 4
TEXT_MAX = 240
CACHE_SECONDS = 6 * 3600
CACHE_SIZE = 200
TONES = ('good', 'bad', 'neutral')

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

INSTRUCTION = f'''You write the insights panel on a household app's dashboard. The household can already see
the section's tiles and charts (JSON "on_screen": figures "now" beside the period just "before", and charts by
bucket). Your job is to tell them what those don't: dig into "details" (product by product spending and prices,
stores, what was thrown out and how late, big purchases, how often things are bought, and what's on hand now)
and find the few things most worth knowing. Write 2 to {MOST} insights.

Rules:
- Don't restate a tile or chart. "Spending rose from X to Y" or "Dairy was the biggest group" is already on
  screen: say nothing the household could read off it. Use on_screen only as context.
- Be specific: name the product, store, date or person, with the number that matters.
- Prefer what's surprising or useful to act on, and connect facts: a price that jumped and the store that's
  cheaper for it, something thrown out often that's still being bought as often, something bought every few days
  that's due for a restock, money sitting unused on a shelf, what to use up this week before it's due, which few
  products drove a spending change.
- One plain sentence each, at most 25 words. A short suggestion is welcome where it follows from the numbers.
  No markdown, no emoji, no greetings.
- Use only what's given. Never invent a number, product, store or person. Round sensibly. A null value means
  there was nothing to work it out from, not zero.
- tone is "good" for good news, "bad" for a problem or cost to fix, "neutral" for a tip or plain observation.
- A generic product (like Milk) covers its brands: below_minimum and buying_rhythm count all its brands together.
  Don't call one brand out of stock or due for a restock while its generic product has some.
- Money is in the given currency; prices are per the given unit. Percents are already percentages.
- With too little data to say anything useful beyond the screen, write one neutral insight saying so.'''

SCHEMA = {
	'type': 'OBJECT',
	'properties': {'insights': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
		'tone': {'type': 'STRING', 'enum': list(TONES)},
		'text': {'type': 'STRING'},
	}, 'required': ['tone', 'text']}}},
	'required': ['insights'],
}


def _figures(board: dict, section: dict, details: dict | None = None) -> dict:
	"""What Gemini reads: the section as the apps show it, with each bucket named, and what's behind it."""
	labels = [b['label'] for b in board['buckets']]

	def chart(c):
		out = {'title': c['title'], 'kind': c['kind']}
		if c.get('unit'):
			out['unit'] = c['unit']
		if c['type'] == 'bars':
			out['by_' + board['bucket']] = {s['label']: dict(zip(labels, s['values'])) for s in c.get('series') or []}
		else:
			out['biggest_first'] = {r['label']: r['value'] for r in c.get('rows') or []}
		return out
	def figure(k):
		out = {'name': k['label'], 'kind': k['kind'], 'now': k['value'], 'before': k['previous'], 'better': k['better']}
		for extra in ('unit', 'detail'):
			if k.get(extra):
				out[extra] = k[extra]
		return out
	return {
		'section': section['title'],
		'period': {'days': board['days'], 'from': board['from'], 'to': board['to'],
			'before_from': board['previous_from'], 'before_to': board['previous_to']},
		'currency': board['currency'],
		'on_screen': {'figures': [figure(k) for k in section['kpis']], 'charts': [chart(c) for c in section['charts']]},
		'details': details,
	}


def _parse(reply: dict) -> list[dict]:
	try:
		parts = reply['candidates'][0]['content']['parts']
		data = json.loads(''.join(p.get('text', '') for p in parts))
		items = data['insights'] if isinstance(data, dict) else data
	except (KeyError, IndexError, TypeError, ValueError):
		raise GrocyError("Gemini's answer couldn't be read. Try again.", 424)
	out = []
	for it in items if isinstance(items, list) else []:
		if not isinstance(it, dict):
			continue
		text = ' '.join(str(it.get('text') or '').split())
		if not text:
			continue
		if len(text) > TEXT_MAX:
			text = text[:TEXT_MAX - 1].rstrip() + '…'
		tone = it.get('tone') if it.get('tone') in TONES else 'neutral'
		out.append({'tone': tone, 'text': text})
	if not out:
		raise GrocyError("Gemini's answer had no insights. Try again.", 424)
	return out[:MOST]


def _google_message(res: httpx.Response) -> str:
	try:
		return str(res.json()['error']['message'])
	except (ValueError, KeyError, TypeError):
		return f'status {res.status_code}'


def clear_cache():
	with _lock:
		_cache.clear()


def insights(ctx, client: httpx.Client | None, section_key: str | None, days=30, to=None, refresh=False) -> dict:
	key = ctx.config.gemini_api_key
	if not key:
		raise GrocyError('This server has no Gemini API key. An admin can add one on its admin page.', 404)
	if not gemini.user_allowed(ctx.db, ctx.user_id):
		raise GrocyError("Your user isn't allowed to use this server's Gemini key. An admin can allow it on the admin page.", 403)
	board = dashboard.dashboard(ctx, days, to)
	if not board['sections']:
		raise GrocyError('There is nothing on the dashboard you can view.', 404)
	section = next((s for s in board['sections'] if s['key'] == (section_key or board['sections'][0]['key'])), None)
	if section is None:
		raise GrocyError(f'No dashboard section {section_key!r} that you can view', 404)

	# What's behind the tiles; custom entities' sections have nothing more than their charts yet
	details = dashboard_details.stock_details(ctx.db, board) if section['key'] == 'stock' else None
	figures = _figures(board, section, details)
	digest = hashlib.sha256(json.dumps([MODEL, INSTRUCTION, figures], sort_keys=True).encode()).hexdigest()
	now = time.time()
	if not refresh:
		with _lock:
			hit = _cache.get(digest)
		if hit and now - hit[0] < CACHE_SECONDS:
			return {**hit[1], 'cached': True}

	body = {
		'systemInstruction': {'parts': [{'text': INSTRUCTION}]},
		'contents': [{'role': 'user', 'parts': [{'text': json.dumps(figures, ensure_ascii=False)}]}],
		'generationConfig': {'responseMimeType': 'application/json', 'responseSchema': SCHEMA, 'temperature': 0.3},
	}
	try:
		res = gemini.forward(client, key, 'POST', f'v1beta/models/{MODEL}:generateContent', {}, json.dumps(body).encode())
	except httpx.TimeoutException:
		raise GrocyError('Gemini took too long to answer.', 424)
	except httpx.HTTPError:
		raise GrocyError("The server couldn't reach Gemini.", 424)
	if res.status_code != 200:
		raise GrocyError(f"Gemini couldn't write insights: {_google_message(res)}", 424)
	try:
		reply = res.json()
	except ValueError:
		raise GrocyError("Gemini's answer couldn't be read. Try again.", 424)

	answer = {'section': section['key'], 'days': board['days'], 'from': board['from'], 'to': board['to'],
		'insights': _parse(reply), 'model': MODEL,
		'generated_at': dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')}
	with _lock:
		_cache[digest] = (now, answer)
		if len(_cache) > CACHE_SIZE:
			for old in sorted(_cache, key=lambda d: _cache[d][0])[:len(_cache) - CACHE_SIZE]:
				del _cache[old]
	return {**answer, 'cached': False}
