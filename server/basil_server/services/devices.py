"""Devices paired with this server: Basil Capture's scanner Pis and Basil Bulk's touch panels (table
basil_devices, migrations 9004 and 9007).

Pairing: an admin asks for a pairing code on the admin page, which shows it as a QR code holding
`basilpair:<server address>/<code>`, and as text. A Capture scans it with its own barcode scanner (or its
owner types the code on the Pi's page); a Bulk panel has no scanner, so its owner types the address and the
code on its touchscreen. Either sends the code to POST /api/basil/devices/pair, saying what kind of device it
is (no kind means a Capture, which didn't send one at first). That makes the device's
row and its own API key, which it then uses like any grocy client, plus /api/basil/devices/me/... for its
settings and heartbeats. Removing the device revokes the key.

Codes are kept in memory: they last ten minutes and are used once, so a restart only cancels the ones
still waiting.
"""

from __future__ import annotations

import datetime as dt
import ipaddress
import json
import re
import secrets
import threading
import time
import unicodedata

from ..db import Database
from ..errors import GrocyError
from . import apikeys

KINDS = ('capture', 'bulk')
CODE_LENGTH = 8
CODE_TTL = 10 * 60
# Crockford's base32: no I, L, O or U, so a code typed by hand can't be misread
CODE_ALPHABET = '0123456789ABCDEFGHJKMNPQRSTVWXYZ'
# What a device counts as online for: it sends a heartbeat every minute
ONLINE_SECONDS = 3 * 60
# Failed pairing attempts allowed per address per minute, so codes can't be guessed
MAX_FAILED_PAIRS = 10

# The settings an admin can change for a device, and what the device uses until they do. These are
# the scan behaviour from Capture's config.yaml; what belongs to the Pi itself (its scanner's device
# path, its web admin token) stays there.
BEEP_NAMES = ('ready', 'success', 'error', 'server_error', 'rejected', 'undo', 'undo_error', 'list', 'list_error')
DEFAULT_SETTINGS = {
	'consume_amount': 1,
	'spoil_on_consume': False,
	'shopping_list_id': 1,
	'shopping_list_amount': 1,
	'consume_timeout_sec': 5,
	'result_display_sec': 5,
	'beeps': {},
}
# A Bulk panel's: the shopping list its cart button adds to (the panel's grocy_list_id substitution). Which
# products it shows is products.bulk (migration 9009), so there's no bulk_field to set any more.
BULK_SETTINGS = {
	'shopping_list_id': 1,
}
SETTINGS_BY_KIND = {'capture': DEFAULT_SETTINGS, 'bulk': BULK_SETTINGS}
# What a heartbeat may report: a Capture's scanner and queue, a Bulk's list
STATUS_KEYS = ('scanner_connected', 'queue_depth', 'last_scan', 'last_result', 'uptime_sec', 'item_count', 'sync_age_sec')

_lock = threading.Lock()
_codes: dict[str, dict] = {}
_failures: dict[str, list[float]] = {}


def _now() -> str:
	return dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ------------------------------------------------------------------ pairing codes

def normalize_code(code: str | None) -> str:
	"""A code as typed or scanned: case, spaces and dashes don't matter, and O, I and L read as 0, 1, 1."""
	code = re.sub(r'[\s-]', '', str(code or '')).upper()
	return code.translate(str.maketrans('OIL', '011'))


def new_code(user_id: int, kind: str | None = None) -> dict:
	"""A pairing code for any kind of device: the device says what it is when it pairs. `kind` is accepted
	for the admin page's older calls and ignored."""
	code = ''.join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
	expires = time.time() + CODE_TTL
	with _lock:
		_forget_expired()
		_codes[code] = {'user_id': user_id, 'expires': expires}
	return {'code': code, 'expires_in': CODE_TTL,
		'expires': dt.datetime.fromtimestamp(expires).strftime('%Y-%m-%d %H:%M:%S')}


def _forget_expired():
	now = time.time()
	for code in [c for c, v in _codes.items() if v['expires'] <= now]:
		del _codes[code]


def take_code(code: str, client: str = '') -> dict:
	"""The pending pairing for a code, used up. Raises if it's wrong, used or expired, or after too many
	wrong codes from the same address."""
	now = time.time()
	with _lock:
		recent = [t for t in _failures.get(client, []) if now - t < 60]
		if len(recent) >= MAX_FAILED_PAIRS:
			_failures[client] = recent
			raise GrocyError('Too many wrong pairing codes. Wait a minute and try again.', 429)
		_forget_expired()
		pending = _codes.pop(normalize_code(code), None)
		if pending is None:
			_failures[client] = recent + [now]
			raise GrocyError('That pairing code is wrong, used or expired. Make a new one on the admin page.', 403)
		_failures.pop(client, None)
	return pending


def cancel_codes():
	"""Forgets every pending code and failure count (for tests)."""
	with _lock:
		_codes.clear()
		_failures.clear()


# ------------------------------------------------------------------ devices

def _slug(name: str) -> str:
	text = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower()
	return re.sub(r'[^a-z0-9]+', '-', text).strip('-')[:40] or 'capture'


def valid_prefix(prefix: str) -> bool:
	"""An MQTT topic prefix: no wildcards, no empty levels, no leading or trailing slash."""
	return bool(prefix) and len(prefix) <= 100 and re.fullmatch(r'[A-Za-z0-9_.-]+(/[A-Za-z0-9_.-]+)*', prefix) is not None


def default_prefix(db: Database, name: str) -> str:
	"""`basil/capture` for the first Capture (today's topics, so an existing Pi and its display carry on),
	then `basil/<name>`: beside it, not under it, so a wildcard on one device never catches another's."""
	taken = {r['topic_prefix'] for r in db.query('SELECT topic_prefix FROM basil_devices')}
	if 'basil/capture' not in taken:
		return 'basil/capture'
	base = f'basil/{_slug(name)}'
	if base == 'basil/capture':
		base = 'basil/capture-2'
	prefix, n = base, 2
	while prefix in taken:
		prefix, n = f'{base}-{n}', n + 1
	return prefix


def clean_settings(values: dict, current: dict | None = None, kind: str = 'capture') -> dict:
	"""A device's settings merged over its current ones, checked. Keys another kind uses are refused."""
	if not isinstance(values, dict):
		raise GrocyError('settings must be an object')
	defaults = SETTINGS_BY_KIND.get(kind, DEFAULT_SETTINGS)
	out = {**defaults, **{k: v for k, v in (current or {}).items() if k in defaults}}
	for key, value in values.items():
		if key not in defaults:
			raise GrocyError(f'Unknown device setting: {key}')
		if key == 'spoil_on_consume':
			if not isinstance(value, bool):
				raise GrocyError('spoil_on_consume must be true or false')
		elif key == 'beeps':
			if not isinstance(value, dict) or any(k not in BEEP_NAMES for k in value) \
					or any(v is not None and (not isinstance(v, str) or len(v) > 40) for v in value.values()):
				raise GrocyError(f'beeps must map some of {", ".join(BEEP_NAMES)} to a beep pattern name or null')
		elif key == 'shopping_list_id':
			if not isinstance(value, int) or isinstance(value, bool) or value < 1:
				raise GrocyError('shopping_list_id must be a list id')
		else:
			if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0 or value > 3600:
				raise GrocyError(f'{key} must be a number above 0')
		out[key] = value
	return out


def _decode(row: dict | None) -> dict | None:
	if row is None:
		return None
	row = dict(row)
	kind = row.get('kind') or 'capture'
	try:
		row['settings'] = clean_settings({}, json.loads(row.get('settings') or '{}'), kind)
	except (ValueError, GrocyError):
		row['settings'] = dict(SETTINGS_BY_KIND.get(kind, DEFAULT_SETTINGS))
	try:
		row['status'] = json.loads(row['status']) if row.get('status') else None
	except ValueError:
		row['status'] = None
	return row


def get(db: Database, device_id: int) -> dict | None:
	return _decode(db.get('basil_devices', device_id))


def list_devices(db: Database) -> list[dict]:
	rows = db.query('''SELECT d.*, u.username FROM basil_devices d LEFT JOIN users u ON u.id = d.user_id
		ORDER BY d.id''')
	now = dt.datetime.now()
	out = []
	for row in rows:
		row = _decode(row)
		seen = row.get('last_seen')
		try:
			row['online'] = bool(seen) and (now - dt.datetime.strptime(seen, '%Y-%m-%d %H:%M:%S')).total_seconds() < ONLINE_SECONDS
		except ValueError:
			row['online'] = False
		out.append(row)
	return out


def device_for_key(db: Database, key: str | None) -> dict | None:
	if not key:
		return None
	return _decode(db.one('''SELECT d.* FROM basil_devices d JOIN api_keys k ON k.id = d.api_key_id
		WHERE k.api_key = ?''', [key]))


def _text(body: dict, key: str, limit: int = 100) -> str | None:
	value = body.get(key)
	if value is None:
		return None
	return str(value).strip()[:limit] or None


def kind_of(body: dict) -> str:
	"""The kind a pairing device says it is; a Capture didn't say at first."""
	kind = body.get('kind') or 'capture'
	if kind not in KINDS:
		raise GrocyError(f'kind must be one of: {", ".join(KINDS)}')
	return kind


def pair(db: Database, pending: dict, body: dict, kind: str = 'capture') -> tuple[dict, str]:
	"""Makes the device for a used pairing code: its row and its API key. Returns both."""
	hostname = _text(body, 'hostname')
	name = _text(body, 'name') or hostname or ('Basil Bulk' if kind == 'bulk' else 'Basil Capture')
	user_id = pending['user_id']
	if db.get('users', user_id) is None:
		raise GrocyError('The user who made this pairing code no longer exists', 403)
	key = apikeys.create_key(db, user_id, f'Device: {name}')
	device_id = db.insert('basil_devices', {
		'name': name,
		'kind': kind,
		'api_key_id': key['id'],
		'user_id': user_id,
		# A Bulk has no MQTT topics
		'topic_prefix': default_prefix(db, name) if kind == 'capture' else None,
		'settings': json.dumps(SETTINGS_BY_KIND[kind]),
		'hardware_id': _text(body, 'hardware_id'),
		'hostname': hostname,
		'version': _text(body, 'version', 40),
		'last_seen': _now(),
	})
	return get(db, device_id), key['api_key']


def update(db: Database, device_id: int, body: dict) -> dict:
	device = get(db, device_id)
	if device is None:
		raise GrocyError('Device does not exist', 404)
	values: dict = {}
	if 'name' in body:
		name = _text(body, 'name')
		if not name:
			raise GrocyError('A device needs a name')
		values['name'] = name
	if 'user_id' in body:
		try:
			user_id = int(body['user_id'])
		except (TypeError, ValueError):
			raise GrocyError('user_id must be a user id')
		if db.get('users', user_id) is None:
			raise GrocyError('User does not exist')
		values['user_id'] = user_id
	if 'topic_prefix' in body and device['kind'] == 'bulk':
		raise GrocyError('A Bulk panel has no topic prefix')
	if 'topic_prefix' in body:
		prefix = str(body.get('topic_prefix') or '').strip()
		if not valid_prefix(prefix):
			raise GrocyError('The topic prefix must look like basil/fridge: letters, digits, - _ . and /, '
				'no wildcards, no leading or trailing /')
		if db.one('SELECT id FROM basil_devices WHERE topic_prefix = ? AND id != ?', [prefix, device_id]):
			raise GrocyError('Another device already uses that topic prefix')
		values['topic_prefix'] = prefix
	if 'settings' in body:
		values['settings'] = json.dumps(clean_settings(body['settings'], device['settings'], device['kind']))
	if not values:
		return device
	# What the device fetches changed: it refetches on its next heartbeat
	if any(k in values for k in ('name', 'topic_prefix', 'settings', 'user_id')):
		values['config_version'] = device['config_version'] + 1
	db.update('basil_devices', device_id, values)
	if 'user_id' in values and device.get('api_key_id'):
		db.update('api_keys', device['api_key_id'], {'user_id': values['user_id']})
	return get(db, device_id)


def remove(db: Database, device_id: int) -> bool:
	device = db.get('basil_devices', device_id)
	if device is None:
		return False
	if device.get('api_key_id'):
		apikeys.revoke_key(db, device['api_key_id'])
	db.delete('basil_devices', device_id)
	return True


def bump_all(db: Database):
	"""Makes every Capture refetch its config: the broker settings, which all of them get, changed."""
	db.execute("UPDATE basil_devices SET config_version = config_version + 1 WHERE kind = 'capture'")


def _admin_url(value) -> str | None:
	"""A device's own web admin page, as it reports it: an http(s) address, or None."""
	if not isinstance(value, str) or len(value) > 200:
		return None
	value = value.strip()
	return value if re.match(r'^https?://[^\s/?#]+(/[^\s]*)?$', value) else None


def _lan_address(address: str | None) -> str | None:
	"""Where a device's heartbeat came from, when that's an address on the home network the admin page
	could open: not a loopback (a proxy on this machine) or a public one (it came through the internet)."""
	try:
		ip = ipaddress.ip_address(address or '')
	except ValueError:
		return None
	return str(ip) if ip.is_private and not ip.is_loopback and not ip.is_link_local else None


def heartbeat(db: Database, device: dict, body: dict, address: str | None = None):
	"""Records a device's report, without moving the database's modification time: clients poll
	/system/db-changed-time to know when to reload, and a heartbeat changes nothing they show. [address] is
	where it came from, so the admin page can link to the device's own page."""
	status = {}
	for key in STATUS_KEYS:
		value = body.get(key)
		if isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) <= 200):
			status[key] = value
	if _admin_url(body.get('admin_url')):
		status['admin_url'] = _admin_url(body.get('admin_url'))
	if _lan_address(address):
		status['address'] = _lan_address(address)
	values = {'last_seen': _now(), 'status': json.dumps(status)}
	version = _text(body, 'version', 40)
	if version:
		values['version'] = version
	mtime = db.changed_time()
	db.update('basil_devices', device['id'], values)
	db.restore_changed_time(mtime)


def config_for(config, db: Database, device: dict) -> dict:
	"""What a device runs with: its settings, whom it acts as, and for a Capture the MQTT broker with its
	topic prefix. A Bulk has no use for the broker, so it never gets its password."""
	user = db.get('users', device['user_id']) or {}
	from . import mqtt  # the broker settings live with the admin page's other settings
	broker = mqtt.settings(config) if device['kind'] == 'capture' else None
	return {
		'device': {'id': device['id'], 'name': device['name'], 'kind': device['kind']},
		'config_version': device['config_version'],
		'user': {'id': user.get('id'), 'username': user.get('username')},
		'settings': device['settings'],
		'mqtt': {**broker, 'topic_prefix': device['topic_prefix'], 'client_id': f"basil-{device['kind']}-{device['id']}"}
			if broker else None,
	}
