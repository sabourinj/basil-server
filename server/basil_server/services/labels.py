"""Label printing and Grocycodes. Port of grocy's WebhookRunner and Grocycode.

Labels print the way they did with grocy: basil-server POSTs the label to a webhook, usually the
brother_ql label service (github.com/sabourinj/brotherql_grocylabels), which renders and prints it.
The settings keep grocy's names (config.py): LABEL_PRINTER_WEBHOOK, LABEL_PRINTER_RUN_SERVER,
LABEL_PRINTER_PARAMS, LABEL_PRINTER_HOOK_JSON and FEATURE_FLAG_LABEL_PRINTER. An admin can also set
the webhook on the admin page (`label_printer_webhook` in basil-settings.json), which wins and turns
FEATURE_FLAG_LABEL_PRINTER on, so the apps show their print buttons.

Two kinds of print:
* Asked for (`GET .../printlabel`): sent while the app waits, and a failure is the app's error:
  400 when no printer is set up, 502 when the printer can't be reached or answers with an error.
* Automatic (a purchase with "label per unit" or "single label", or a reprint when opening or moving
  changes the due date): sent in the background, one at a time, so a purchase never waits on the
  printer or fails because of it. Failures are logged. grocy sent these inside the purchase, and a
  printer that was off failed the purchase.
"""

from __future__ import annotations

import logging
import queue
import threading

import httpx

from ..errors import GrocyError

log = logging.getLogger(__name__)

TYPES = ('p', 'b', 'c', 'r')
# The brotherql_grocylabels Home Assistant add-on, as another add-on reaches it. 98a9a3ce is the hash Home
# Assistant makes from the repository's URL (https://github.com/sabourinj/brotherql_grocylabels), so it's the
# same on every install. Its defaults match grocy's: a 2D (DataMatrix) grocycode, sent as JSON.
HOME_ASSISTANT_ADDON_WEBHOOK = 'http://98a9a3ce-brotherql-grocylabels:8000/print'
# brother_ql answers once the label is printed, which takes a few seconds (grocy waited 2)
TIMEOUT = 20


def grocycode(kind: str, object_id, extra: list | None = None) -> str:
	return ':'.join(['grcy', kind, str(object_id)] + [str(e) for e in (extra or [])])


def parse_grocycode(code: str) -> tuple[str, str, list[str]] | None:
	parts = code.split(':')
	if len(parts) < 3 or parts[0] != 'grcy' or parts[1] not in TYPES:
		return None
	return parts[1], parts[2], parts[3:]


def _form_value(value) -> str:
	# What PHP's http_build_query (Guzzle's form_params) sends
	if value is None or value is False:
		return ''
	if value is True:
		return '1'
	return str(value)


def _flatten(data, prefix=''):
	"""Nested data as form fields, the way grocy sends them: details[product][name]=Milk."""
	items = []
	if isinstance(data, dict):
		for k, v in data.items():
			items += _flatten(v, f'{prefix}[{k}]' if prefix else str(k))
	elif isinstance(data, list):
		for i, v in enumerate(data):
			items += _flatten(v, f'{prefix}[{i}]')
	else:
		items.append((prefix, _form_value(data)))
	return items


class PrinterError(Exception):
	pass


def _short(text: str, limit: int = 200) -> str:
	text = ' '.join((text or '').split())
	return text if len(text) <= limit else text[:limit] + '…'


def post(url: str, data: dict, as_json: bool = True, client: httpx.Client | None = None):
	"""POSTs one label to the webhook. Raises PrinterError, with a message for people, when it fails."""
	own = client is None
	client = client or httpx.Client(timeout=TIMEOUT)
	try:
		if as_json:
			res = client.post(url, json=data, timeout=TIMEOUT)
		else:
			res = client.post(url, data=dict(_flatten(data)), timeout=TIMEOUT)
	except httpx.TimeoutException:
		raise PrinterError(f"The label printer at {url} didn't answer within {TIMEOUT} seconds. Check that it's on and has labels.")
	except httpx.InvalidURL:
		raise PrinterError(f'The label printer address {url!r} is not a valid URL.')
	except httpx.HTTPError as ex:
		raise PrinterError(f"Couldn't reach the label printer at {url}: {ex}")
	finally:
		if own:
			client.close()
	if res.status_code >= 400:
		detail = _short(res.text)
		raise PrinterError(f'The label printer at {url} answered {res.status_code}' + (f': {detail}' if detail else ''))


def admin_webhook(config) -> str | None:
	return (config.server_settings().get('label_printer_webhook') or '').strip() or None


def webhook(config) -> str:
	return config['LABEL_PRINTER_WEBHOOK'] or ''


def webhook_source(config) -> str | None:
	"""Where the webhook comes from: 'admin' (the admin page), 'settings' (grocy's setting) or None."""
	if admin_webhook(config):
		return 'admin'
	if (config.settings.get('LABEL_PRINTER_WEBHOOK') or '').strip():
		return 'settings'
	return None


def label_data(config, base: dict) -> dict:
	return {**base, **(config['LABEL_PRINTER_PARAMS'] or {})}


def _client(config) -> httpx.Client | None:
	# Tests put a client with a fake printer here
	return getattr(config, 'label_http_client', None)


def print_now(config, data: dict):
	"""A label someone asked for: sent now, and failures raise GrocyError for the app.
	With LABEL_PRINTER_RUN_SERVER off the caller prints it, from the data the route returns (grocy's way)."""
	if not config['LABEL_PRINTER_RUN_SERVER']:
		return
	url = webhook(config).strip()
	if not url:
		raise GrocyError('No label printer is set up on Basil Server. An admin can add its address on the admin page.')
	try:
		post(url, data, config['LABEL_PRINTER_HOOK_JSON'], _client(config))
	except PrinterError as ex:
		log.warning('Label printer: %s', ex)
		raise GrocyError(str(ex), 502)


# ------------------------------------------------------------------ automatic labels, in the background

_jobs: queue.Queue = queue.Queue()
_worker: threading.Thread | None = None
_worker_lock = threading.Lock()


def _work():
	while True:
		url, data, as_json, client = _jobs.get()
		try:
			post(url, data, as_json, client)
		except PrinterError as ex:
			log.warning('Label printer: %s', ex)
		except Exception:
			log.exception('Label printer: printing failed')
		finally:
			_jobs.task_done()


def print_later(config, data: dict):
	"""An automatic label (on purchase, or a reprint): queued, printed in order, failures logged."""
	if not config['FEATURE_FLAG_LABEL_PRINTER'] or not config['LABEL_PRINTER_RUN_SERVER']:
		return
	url = webhook(config).strip()
	if not url:
		return
	global _worker
	with _worker_lock:
		if _worker is None or not _worker.is_alive():
			_worker = threading.Thread(target=_work, name='label-printer', daemon=True)
			_worker.start()
	_jobs.put((url, data, config['LABEL_PRINTER_HOOK_JSON'], _client(config)))


def wait_for_queue():
	"""Blocks until every queued label has been sent (for tests)."""
	_jobs.join()
