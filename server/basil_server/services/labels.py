"""Label printer webhook and Grocycodes. Port of grocy's WebhookRunner and Grocycode."""

from __future__ import annotations

import logging

import httpx

log = logging.getLogger(__name__)

TYPES = ('p', 'b', 'c', 'r')


def grocycode(kind: str, object_id, extra: list | None = None) -> str:
	return ':'.join(['grcy', kind, str(object_id)] + [str(e) for e in (extra or [])])


def parse_grocycode(code: str) -> tuple[str, str, list[str]] | None:
	parts = code.split(':')
	if len(parts) < 3 or parts[0] != 'grcy' or parts[1] not in TYPES:
		return None
	return parts[1], parts[2], parts[3:]


def _flatten(data, prefix=''):
	items = []
	if isinstance(data, dict):
		for k, v in data.items():
			items += _flatten(v, f'{prefix}[{k}]' if prefix else str(k))
	elif isinstance(data, list):
		for i, v in enumerate(data):
			items += _flatten(v, f'{prefix}[{i}]')
	else:
		items.append((prefix, '' if data is None else str(data)))
	return items


def run_webhook(url: str, data: dict, as_json: bool = True):
	if not url:
		return
	try:
		if as_json:
			httpx.post(url, json=data, timeout=10)
		else:
			httpx.post(url, data=dict(_flatten(data)), timeout=10)
	except httpx.HTTPError as ex:
		log.warning('Label printer webhook failed: %s', ex)


def label_data(config, base: dict) -> dict:
	return {**base, **(config['LABEL_PRINTER_PARAMS'] or {})}


def maybe_print(config, data: dict, only_if_feature_enabled: bool = True):
	"""Calls the label printer webhook when grocy would."""
	if only_if_feature_enabled and not config['FEATURE_FLAG_LABEL_PRINTER']:
		return
	if config['LABEL_PRINTER_RUN_SERVER']:
		run_webhook(config['LABEL_PRINTER_WEBHOOK'], data, config['LABEL_PRINTER_HOOK_JSON'])
