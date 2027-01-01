"""Dashboard insights (feature "dashboard_insights"): Gemini reads one dashboard section's figures and writes
a few short sentences about them, with the server's key, so Basil Web and Basil for Android show the same words.

The figures are the ones services/dashboard.py works out for the caller, so a section they can't view is never
sent. Google gets only the section's numbers and names (KPIs, charts, product groups, products, people), never
the API key or anything else from the database.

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
from . import dashboard, gemini

MODEL = 'gemini-flash-latest'
MOST = 4
TEXT_MAX = 240
CACHE_SECONDS = 6 * 3600
CACHE_SIZE = 200
TONES = ('good', 'bad', 'neutral')

_cache: dict[str, tuple[float, dict]] = {}
_lock = threading.Lock()

INSTRUCTION = f'''You write the insights panel on a household app's dashboard. You get one section of the
dashboard as JSON: figures over a period ("now") beside the period of the same length just before ("before"),
and charts split into buckets of that period. Write 2 to {MOST} brief insights for the household.

Rules:
- One plain sentence each, at most 20 words. No markdown, no emoji, no greetings.
- Use only the figures given. Never invent a number, product, group or person. Round sensibly.
- Lead with what matters most: big changes from the period before, where the money went, what was thrown out
  most, who did the most, a busy or quiet stretch in the charts.
- "better" says which way is good for a figure ("up" or "down"); use it for the tone. A null value means there
  was nothing to work it out from: don't treat it as zero.
- tone is "good" for good news, "bad" for something to improve, "neutral" otherwise.
- Money is in the given currency. Percent figures are already percentages.
- With too little data to say anything useful, write one neutral insight saying so.'''

SCHEMA = {
	'type': 'OBJECT',
	'properties': {'insights': {'type': 'ARRAY', 'items': {'type': 'OBJECT', 'properties': {
		'tone': {'type': 'STRING', 'enum': list(TONES)},
		'text': {'type': 'STRING'},
	}, 'required': ['tone', 'text']}}},
	'required': ['insights'],
}


def _figures(board: dict, section: dict) -> dict:
	"""What Gemini reads: the section in short, with each bucket named."""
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
		'figures': [figure(k) for k in section['kpis']],
		'charts': [chart(c) for c in section['charts']],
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

	figures = _figures(board, section)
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
