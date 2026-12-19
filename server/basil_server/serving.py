"""Running the server: plain HTTP, plus HTTPS when a certificate is configured.

HTTP always stays on (port 9283 by default): Home Assistant's ingress and other apps on the
same machine connect over it. HTTPS runs beside it on its own port with a certificate from
files, such as Let's Encrypt's fullchain.pem and privkey.pem. Let's Encrypt certificates last
90 days and are renewed in place, so the files are checked every hour and a renewed
certificate is loaded into the running server without a restart.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import ssl
from dataclasses import dataclass, field
from pathlib import Path

import uvicorn

log = logging.getLogger('basil_server')

RELOAD_EVERY = int(os.environ.get('BASIL_CERT_CHECK_SECONDS') or 3600)  # how often to look for a renewal


@dataclass
class TLS:
	"""A server certificate from files, reloadable in place."""

	certfile: Path
	keyfile: Path
	context: ssl.SSLContext = field(init=False)
	names: list[str] = field(init=False, default_factory=list)
	not_after: str | None = field(init=False, default=None)
	_stamp: tuple = field(init=False, default=())

	def __post_init__(self):
		self.certfile, self.keyfile = Path(self.certfile), Path(self.keyfile)
		self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
		self.context.minimum_version = ssl.TLSVersion.TLSv1_2
		self.load()

	def _files_stamp(self) -> tuple:
		return tuple((p.stat().st_mtime_ns, p.stat().st_size) for p in (self.certfile, self.keyfile))

	def load(self):
		# Loading into the same context changes the certificate for every new connection
		self.context.load_cert_chain(self.certfile, self.keyfile)
		self._stamp = self._files_stamp()
		self.names, self.not_after = cert_names(self.certfile)
		log.info('HTTPS certificate for %s, valid until %s', ', '.join(self.names) or '?', self.not_after or '?')

	def reload_if_changed(self) -> bool:
		try:
			if self._files_stamp() == self._stamp:
				return False
			self.load()
			return True
		except (OSError, ssl.SSLError) as ex:
			# Mid-renewal, or a broken file: keep serving the certificate already loaded
			log.warning('Could not load the renewed HTTPS certificate (%s); keeping the current one', ex)
			return False


def cert_names(certfile: Path) -> tuple[list[str], str | None]:
	"""The DNS names a certificate is for, and when it expires."""
	try:
		info = ssl._ssl._test_decode_cert(str(certfile))  # noqa: SLF001 - the stdlib has no public way
	except Exception:  # noqa: BLE001
		return [], None
	names = [value for kind, value in info.get('subjectAltName', ()) if kind == 'DNS']
	if not names:
		names = [value for rdn in info.get('subject', ()) for key, value in rdn if key == 'commonName']
	return names, info.get('notAfter')


def tls_from_config(certfile: str | None, keyfile: str | None) -> TLS | None:
	if not certfile and not keyfile:
		return None
	if not certfile or not keyfile:
		log.error('HTTPS needs both a certificate and a key file; serving HTTP only')
		return None
	try:
		return TLS(Path(certfile), Path(keyfile))
	except (OSError, ssl.SSLError) as ex:
		log.error('Could not load the HTTPS certificate %s / %s (%s); serving HTTP only', certfile, keyfile, ex)
		return None


class _Server(uvicorn.Server):
	# Signals are handled once for both servers in run(), not by each server
	@contextlib.contextmanager
	def capture_signals(self):
		yield


async def _reload_loop(tls: TLS):
	while True:
		await asyncio.sleep(RELOAD_EVERY)
		if tls.reload_if_changed():
			log.info('Loaded the renewed HTTPS certificate')


async def _serve(servers: list[uvicorn.Server], tls: TLS | None):
	loop = asyncio.get_running_loop()

	def stop():
		for s in servers:
			s.force_exit = s.should_exit
			s.should_exit = True

	for sig in (signal.SIGINT, signal.SIGTERM):
		with contextlib.suppress(NotImplementedError, RuntimeError):
			loop.add_signal_handler(sig, stop)

	reloader = asyncio.create_task(_reload_loop(tls)) if tls else None
	try:
		await asyncio.gather(*(s.serve() for s in servers))
	finally:
		if reloader:
			reloader.cancel()


def run(app, host: str, port: int, https_port: int, tls: TLS | None):
	common = {'host': host, 'proxy_headers': True, 'forwarded_allow_ips': os.environ.get('FORWARDED_ALLOW_IPS', '127.0.0.1')}
	servers = [_Server(uvicorn.Config(app, port=port, **common))]
	if tls:
		servers.append(_Server(uvicorn.Config(app, port=https_port, ssl_certfile=str(tls.certfile),
			ssl_context_factory=lambda config, default: tls.context, **common)))
		app.state.https = {'port': https_port, 'tls': tls}
	asyncio.run(_serve(servers, tls))
