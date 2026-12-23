"""HTTPS: certificates from files (as Let's Encrypt writes them), reloading renewals, and both ports serving."""

import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import time

import httpx
import pytest

from basil_server.config import Config
from basil_server.serving import TLS, tls_from_config

pytestmark = pytest.mark.skipif(shutil.which('openssl') is None, reason='needs the openssl command')
WINDOWS = sys.platform == 'win32'


def make_cert(folder, name):
	"""A self-signed stand-in for Let's Encrypt's fullchain.pem and privkey.pem."""
	folder.mkdir(parents=True, exist_ok=True)
	cert, key = folder / 'fullchain.pem', folder / 'privkey.pem'
	subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2',
		'-keyout', str(key), '-out', str(cert), '-subj', f'/CN={name}',
		'-addext', f'subjectAltName=DNS:{name},IP:127.0.0.1'], check=True, capture_output=True)
	return cert, key


def test_certificate_names_and_reload(tmp_path):
	cert, key = make_cert(tmp_path / 'live', 'basil.test')
	tls = TLS(cert, key)
	assert tls.names == ['basil.test'] and tls.not_after
	assert not tls.reload_if_changed()

	# A renewal writes new files in place
	new_cert, new_key = make_cert(tmp_path / 'renewed', 'renewed.test')
	shutil.copy(new_cert, cert)
	shutil.copy(new_key, key)
	assert tls.reload_if_changed()
	assert tls.names == ['renewed.test']

	# A half-written renewal keeps the certificate already loaded
	cert.write_text('not a certificate')
	assert not tls.reload_if_changed()
	assert tls.names == ['renewed.test']


def test_missing_or_partial_config_serves_http_only(tmp_path):
	assert tls_from_config(None, None) is None
	assert tls_from_config(str(tmp_path / 'fullchain.pem'), None) is None
	assert tls_from_config(str(tmp_path / 'fullchain.pem'), str(tmp_path / 'privkey.pem')) is None


def test_home_assistant_ssl_option(tmp_path, monkeypatch):
	for name in ('BASIL_SSL_CERTFILE', 'BASIL_SSL_KEYFILE'):
		monkeypatch.delenv(name, raising=False)
	options = tmp_path / 'options.json'
	options.write_text('{"ssl": true, "certfile": "fullchain.pem", "keyfile": "privkey.pem"}')
	monkeypatch.setenv('BASIL_OPTIONS_FILE', str(options))
	monkeypatch.setenv('BASIL_SSL_DIR', '/ssl')
	config = Config(tmp_path / 'data')
	assert config.ssl_certfile == '/ssl/fullchain.pem'
	assert config.ssl_keyfile == '/ssl/privkey.pem'
	assert config.https_port == 9443


def trusting(cert):
	return ssl.create_default_context(cafile=str(cert))


def free_port():
	with socket.socket() as s:
		s.bind(('127.0.0.1', 0))
		return s.getsockname()[1]


def test_serves_http_and_https_together(tmp_path):
	cert, key = make_cert(tmp_path / 'cert', 'basil.test')
	http_port, https_port = free_port(), free_port()
	env = {k: v for k, v in os.environ.items() if not k.startswith(('BASIL_', 'SUPERVISOR'))}
	env['BASIL_CERT_CHECK_SECONDS'] = '1'
	proc = subprocess.Popen([sys.executable, '-m', 'basil_server', '--data', str(tmp_path / 'data'), 'serve',
		'--host', '127.0.0.1', '--port', str(http_port), '--https-port', str(https_port),
		'--ssl-certfile', str(cert), '--ssl-keyfile', str(key)],
		env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
		# Windows can't send SIGINT to a child; Ctrl-Break goes to its own process group instead
		creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if WINDOWS else 0)
	try:
		deadline = time.time() + 20
		while True:
			try:
				plain = httpx.get(f'http://127.0.0.1:{http_port}/')
				secure = httpx.get(f'https://127.0.0.1:{https_port}/', verify=trusting(cert))
				break
			except httpx.TransportError:
				if time.time() > deadline or proc.poll() is not None:
					raise
				time.sleep(0.2)
		assert plain.json()['name'] == 'basil-server'
		assert secure.json()['name'] == 'basil-server'

		key_value = (tmp_path / 'data' / 'initial-api-key.txt').read_text().strip()
		me = httpx.get(f'https://127.0.0.1:{https_port}/api/admin/me', headers={'GROCY-API-KEY': key_value},
			verify=trusting(cert)).json()
		assert me['https']['port'] == https_port and me['https']['names'] == ['basil.test']

		# A renewal written in place is served to new connections without a restart
		new_cert, new_key = make_cert(tmp_path / 'renewed', 'renewed.test')
		shutil.copy(new_key, key)
		shutil.copy(new_cert, cert)
		deadline = time.time() + 10
		while True:
			try:
				me = httpx.get(f'https://127.0.0.1:{https_port}/api/admin/me', headers={'GROCY-API-KEY': key_value},
					verify=trusting(new_cert)).json()
				break
			except httpx.TransportError:
				if time.time() > deadline:
					raise
				time.sleep(0.3)
		assert me['https']['names'] == ['renewed.test']
	finally:
		proc.send_signal(signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT)
		try:
			out, _ = proc.communicate(timeout=15)
		except subprocess.TimeoutExpired:
			_kill_tree(proc)
			raise
	# One Ctrl-C stops both servers cleanly (Windows' Ctrl-Break isn't a clean stop, so just that it stopped)
	if not WINDOWS:
		assert proc.returncode == 0, out
		assert out.count('Application shutdown complete') == 2, out


def _kill_tree(proc):
	"""Stops the server and anything it started, so a failed run leaves nothing behind."""
	if WINDOWS:
		subprocess.run(['taskkill', '/F', '/T', '/PID', str(proc.pid)], capture_output=True)
	proc.kill()
	proc.communicate()
