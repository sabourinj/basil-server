"""The MQTT broker that Basil Capture devices use. The broker is the user's own service (Home Assistant's
Mosquitto add-on, or any other); this server only keeps its address and credentials, set on the admin
page, and hands them to paired devices (services/devices.py). It never subscribes or publishes itself.

The settings live in basil-settings.json under "mqtt": {"host", "port", "username", "password", "tls"}.
The admin page never gets the password back, only whether one is set.

test() makes one MQTT 3.1.1 CONNECT by hand and reads the CONNACK, so checking the credentials needs no
MQTT library.
"""

from __future__ import annotations

import socket
import ssl
import struct

from ..errors import GrocyError

DEFAULT_PORT = 1883
DEFAULT_TLS_PORT = 8883

CONNACK_ERRORS = {
	1: 'The broker refused the MQTT protocol version.',
	2: 'The broker refused the client id.',
	3: 'The broker is unavailable.',
	4: 'The broker refused the username or password.',
	5: 'The broker says this user is not allowed to connect.',
}


def settings(config) -> dict | None:
	"""The broker settings, password included, or None when no broker is set."""
	raw = config.server_settings().get('mqtt')
	if not isinstance(raw, dict) or not raw.get('host'):
		return None
	tls = bool(raw.get('tls'))
	return {
		'host': raw['host'],
		'port': int(raw.get('port') or (DEFAULT_TLS_PORT if tls else DEFAULT_PORT)),
		'username': raw.get('username') or None,
		'password': raw.get('password') or None,
		'tls': tls,
	}


def public(config) -> dict | None:
	"""The broker settings for the admin page: the password only as whether it is set."""
	s = settings(config)
	if s is None:
		return None
	password = s.pop('password')
	return {**s, 'password_set': bool(password)}


def clean(body: dict, current: dict | None) -> dict | None:
	"""New broker settings from the admin page, checked. A missing password keeps the current one; an
	empty host clears everything."""
	host = str(body.get('host') or '').strip()
	if not host:
		return None
	if len(host) > 253 or any(c.isspace() or c in '/:@' for c in host):
		raise GrocyError("The broker's host must be a name or address like 192.168.1.10, with no http:// or port")
	tls = body.get('tls', False)
	if not isinstance(tls, bool):
		raise GrocyError('tls must be true or false')
	port = body.get('port') or (DEFAULT_TLS_PORT if tls else DEFAULT_PORT)
	try:
		port = int(port)
	except (TypeError, ValueError):
		raise GrocyError('The port must be a number')
	if not 1 <= port <= 65535:
		raise GrocyError('The port must be between 1 and 65535')
	username = str(body.get('username') or '').strip() or None
	if 'password' in body:
		password = str(body.get('password') or '') or None
	else:
		password = (current or {}).get('password')
	for value in (username, password):
		if value is not None and len(value) > 200:
			raise GrocyError('The username and password must be under 200 characters')
	return {'host': host, 'port': port, 'username': username, 'password': password, 'tls': tls}


def _string(value: str) -> bytes:
	data = value.encode('utf-8')
	return struct.pack('!H', len(data)) + data


def connect_packet(client_id: str, username: str | None, password: str | None) -> bytes:
	flags = 0x02  # clean session
	payload = _string(client_id)
	if username is not None:
		flags |= 0x80
		payload += _string(username)
		if password is not None:
			flags |= 0x40
			payload += _string(password)
	variable = _string('MQTT') + bytes([4, flags]) + struct.pack('!H', 10)  # MQTT 3.1.1, keepalive 10 s
	body = variable + payload
	length, encoded = len(body), b''
	while True:
		byte, length = length % 128, length // 128
		encoded += bytes([byte | (0x80 if length else 0)])
		if not length:
			break
	return b'\x10' + encoded + body


def _read(sock, n: int) -> bytes:
	data = b''
	while len(data) < n:
		chunk = sock.recv(n - len(data))
		if not chunk:
			break
		data += chunk
	return data


def test(s: dict, timeout: float = 5) -> None:
	"""Connects with these settings and disconnects. Raises GrocyError saying what went wrong."""
	where = f"{s['host']}:{s['port']}"
	try:
		sock = socket.create_connection((s['host'], s['port']), timeout=timeout)
	except socket.gaierror:
		raise GrocyError(f"No such host: {s['host']}")
	except OSError as ex:
		raise GrocyError(f"Couldn't reach the broker at {where}: {ex.strerror or ex}")
	try:
		if s.get('tls'):
			try:
				sock = ssl.create_default_context().wrap_socket(sock, server_hostname=s['host'])
			except (ssl.SSLError, OSError) as ex:
				raise GrocyError(f'The TLS handshake with {where} failed: {ex}')
		try:
			sock.sendall(connect_packet('basil-server-test', s.get('username'), s.get('password')))
			reply = _read(sock, 4)
		except OSError as ex:
			raise GrocyError(f"The broker at {where} didn't answer: {ex.strerror or ex}")
		if len(reply) < 4 or reply[0] != 0x20:
			raise GrocyError(f"{where} didn't answer like an MQTT broker. Check the port"
				+ (' and whether it expects TLS.' if not s.get('tls') else '.'))
		code = reply[3]
		if code:
			raise GrocyError(CONNACK_ERRORS.get(code, f'The broker refused the connection (code {code}).'))
		try:
			sock.sendall(b'\xe0\x00')  # DISCONNECT
		except OSError:
			pass
	finally:
		sock.close()
