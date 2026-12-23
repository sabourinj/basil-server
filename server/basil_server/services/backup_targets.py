"""Where scheduled backups are copied to, besides the data folder: Google Drive or a WebDAV folder.

Kept in basil-settings.json under "backup_cloud", set on the admin page. Its secrets (the OAuth client secret
and refresh token, the WebDAV password) are never sent back to the page, only whether they're set.

Google Drive
	Google lets an app into someone's Drive only through an OAuth client registered in a Google Cloud project,
	and a self-hosted server can't share one, so the admin brings their own: a client of type "TVs and Limited
	Input devices", whose sign-in needs no address for Google to send the browser back to (a home server
	usually has none). Connecting shows a code to enter at google.com/device, from any phone or computer;
	the server waits for the answer and keeps the refresh token. It asks only for drive.file: it sees the
	files it made (a Basil folder at the top of the Drive, its Backup folder, and the backups in it) and
	nothing else in the Drive. Old backups go to the Drive's trash, which empties itself after 30 days.

WebDAV
	A folder's address, a username and a password (an app password, best), for Nextcloud, ownCloud, a
	Synology or QNAP NAS, Koofr, a Home Assistant share, or any other WebDAV server.

HTTP goes through httpx; the tests swap in a transport of their own (TRANSPORT).
"""

from __future__ import annotations

import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit, urlunsplit

import httpx

from ..errors import GrocyError

TRANSPORT: httpx.BaseTransport | None = None  # the tests' stand-in for the network
TIMEOUT = httpx.Timeout(30.0, read=300.0, write=300.0)

GOOGLE_DEVICE_CODE = 'https://oauth2.googleapis.com/device/code'
GOOGLE_TOKEN = 'https://oauth2.googleapis.com/token'
DRIVE_FILES = 'https://www.googleapis.com/drive/v3/files'
DRIVE_UPLOAD = 'https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable'
DRIVE_ABOUT = 'https://www.googleapis.com/drive/v3/about?fields=user(emailAddress,displayName)'
DRIVE_SCOPE = 'https://www.googleapis.com/auth/drive.file'
DRIVE_PARENT = 'Basil'  # at the top of the Drive
DRIVE_FOLDER = 'Backup'  # in it: the backups
DRIVE_FOLDER_NAME = f'{DRIVE_PARENT}/{DRIVE_FOLDER}'
FOLDER_MIME = 'application/vnd.google-apps.folder'
TYPES = ('gdrive', 'webdav')


def _client() -> httpx.Client:
	return httpx.Client(transport=TRANSPORT, timeout=TIMEOUT, follow_redirects=False)


def _unreachable(what: str, ex: Exception) -> GrocyError:
	return GrocyError(f"{what} couldn't be reached: {ex.__class__.__name__}{': ' + str(ex) if str(ex) else ''}", 502)


def raw(config) -> dict | None:
	s = config.server_settings().get('backup_cloud')
	return s if isinstance(s, dict) and s.get('type') in TYPES else None


def public(config) -> dict | None:
	"""The cloud target for the admin page: secrets only as whether they're set."""
	s = raw(config)
	if s is None:
		return None
	if s['type'] == 'gdrive':
		return {'type': 'gdrive', 'client_id': s.get('client_id'), 'client_secret_set': bool(s.get('client_secret')),
			'connected': bool(s.get('refresh_token')), 'account': s.get('account'), 'folder': DRIVE_FOLDER_NAME}
	return {'type': 'webdav', 'url': s.get('url'), 'username': s.get('username'), 'password_set': bool(s.get('password'))}


def clean(body: dict | None, current: dict | None) -> dict | None:
	"""A new cloud target from the admin page, checked. A left-out secret keeps the saved one; type "none" or
	no type clears it."""
	body = body or {}
	kind = body.get('type') or 'none'
	if kind == 'none':
		return None
	if kind not in TYPES:
		raise GrocyError('The cloud target\'s type must be none, gdrive or webdav')
	same = current if current and current.get('type') == kind else {}

	def secret(key):
		if key in body:
			value = str(body.get(key) or '').strip()
			return value or None
		return same.get(key)

	if kind == 'gdrive':
		client_id = str(body.get('client_id', same.get('client_id')) or '').strip()
		if not client_id.endswith('.apps.googleusercontent.com') or len(client_id) > 200 or any(c.isspace() for c in client_id):
			raise GrocyError('The client ID must be a Google OAuth client ID, ending .apps.googleusercontent.com')
		client_secret = secret('client_secret')
		if not client_secret:
			raise GrocyError('The client secret is needed too')
		out = {'type': 'gdrive', 'client_id': client_id, 'client_secret': client_secret}
		if client_id == same.get('client_id'):
			# The same client: stay connected, to the same folder
			out.update({k: same[k] for k in ('refresh_token', 'folder_id', 'account') if same.get(k)})
		return out

	url = str(body.get('url', same.get('url')) or '').strip()
	parts = urlsplit(url)
	if parts.scheme not in ('http', 'https') or not parts.netloc or any(c.isspace() for c in parts.netloc) or len(url) > 500 \
			or parts.query or parts.fragment:
		raise GrocyError('The WebDAV address must look like https://cloud.example.org/remote.php/dav/files/alex/Basil')
	# A folder name with spaces, as typed: encoded once (what's encoded already stays as it is)
	url = urlunsplit((parts.scheme, parts.netloc, quote(parts.path, safe="/%:@!$&'()*+,;=-._~"), '', ''))
	if not url.endswith('/'):
		url += '/'
	username = str(body.get('username', same.get('username')) or '').strip() or None
	password = secret('password')
	for value in (username, password):
		if value is not None and len(value) > 300:
			raise GrocyError('The username and password must be shorter')
	return {'type': 'webdav', 'url': url, 'username': username, 'password': password}


def from_settings(config):
	s = raw(config)
	if s is None:
		return None
	if s['type'] == 'gdrive':
		return GoogleDrive(config, s) if s.get('refresh_token') else None
	return WebDav(s)


# ------------------------------------------------------------------ Google Drive

_device: dict = {}  # the sign-in waiting for its answer: {'device_code', 'client_id', 'expires', 'interval'}
_tokens: dict = {}  # client_id -> (access token, when it runs out)


def _google_error(res: httpx.Response) -> str:
	try:
		data = res.json()
	except ValueError:
		return f'Google answered {res.status_code}'
	err = data.get('error')
	if isinstance(err, dict):
		return err.get('message') or f'Google answered {res.status_code}'
	return data.get('error_description') or err or f'Google answered {res.status_code}'


def gdrive_connect(config) -> dict:
	"""Starts Google's sign-in for devices: a code for the admin to enter at Google's address."""
	s = raw(config)
	if not s or s['type'] != 'gdrive':
		raise GrocyError('Save a Google Drive client ID and secret first')
	try:
		with _client() as c:
			res = c.post(GOOGLE_DEVICE_CODE, data={'client_id': s['client_id'], 'scope': DRIVE_SCOPE})
	except httpx.HTTPError as ex:
		raise _unreachable('Google', ex)
	if res.status_code != 200:
		message = _google_error(res)
		if 'invalid_client' in message or res.status_code == 401:
			message = ('Google doesn\'t know this client. Check the client ID, and that it\'s of type "TVs and '
				'Limited Input devices"')
		raise GrocyError(f'Google refused: {message}', 400)
	data = res.json()
	_device.clear()
	_device.update({'device_code': data['device_code'], 'client_id': s['client_id'],
		'expires': time.time() + int(data.get('expires_in') or 1800), 'interval': int(data.get('interval') or 5)})
	return {'user_code': data['user_code'], 'verification_url': data.get('verification_url') or data.get('verification_uri')
		or 'https://www.google.com/device', 'expires_in': int(data.get('expires_in') or 1800), 'interval': _device['interval']}


def gdrive_poll(config) -> dict:
	"""Whether the admin has answered Google's sign-in: pending, connected, denied or expired."""
	s = raw(config)
	if not _device or not s or s['type'] != 'gdrive' or _device.get('client_id') != s['client_id']:
		return {'state': 'expired'}
	if time.time() > _device['expires']:
		_device.clear()
		return {'state': 'expired'}
	try:
		with _client() as c:
			res = c.post(GOOGLE_TOKEN, data={'client_id': s['client_id'], 'client_secret': s['client_secret'],
				'device_code': _device['device_code'], 'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'})
	except httpx.HTTPError as ex:
		raise _unreachable('Google', ex)
	data = res.json() if res.headers.get('content-type', '').startswith('application/json') else {}
	if res.status_code != 200:
		error = data.get('error')
		if error in ('authorization_pending', 'slow_down'):
			if error == 'slow_down':
				_device['interval'] += 5
			return {'state': 'pending', 'interval': _device['interval']}
		_device.clear()
		if error == 'access_denied':
			return {'state': 'denied'}
		if error == 'expired_token':
			return {'state': 'expired'}
		raise GrocyError(f'Google refused: {_google_error(res)}', 400)
	_device.clear()
	if not data.get('refresh_token'):
		raise GrocyError('Google sent no refresh token. Remove Basil from your Google account\'s third-party access, '
			'then connect again.', 400)
	_tokens[s['client_id']] = (data['access_token'], time.time() + int(data.get('expires_in') or 3600) - 60)
	drive = GoogleDrive(config, {**s, 'refresh_token': data['refresh_token']})
	account = drive.account()
	config.save_server_settings({'backup_cloud': {**s, 'refresh_token': data['refresh_token'], 'account': account,
		'folder_id': None}})
	return {'state': 'connected', 'account': account}


class GoogleDrive:
	label = 'Google Drive'

	def __init__(self, config, settings: dict):
		self.config = config
		self.s = settings

	def _token(self, force: bool = False) -> str:
		cached = _tokens.get(self.s['client_id'])
		if cached and not force and cached[1] > time.time():
			return cached[0]
		try:
			with _client() as c:
				res = c.post(GOOGLE_TOKEN, data={'client_id': self.s['client_id'], 'client_secret': self.s['client_secret'],
					'refresh_token': self.s['refresh_token'], 'grant_type': 'refresh_token'})
		except httpx.HTTPError as ex:
			raise _unreachable('Google', ex)
		if res.status_code != 200:
			message = _google_error(res)
			if 'invalid_grant' in message or 'expired or revoked' in message:
				message = ('Google no longer accepts the connection (it was revoked, or the Google Cloud app is still '
					'in Testing, where it lasts 7 days). Connect again.')
			raise GrocyError(f'Google Drive: {message}', 502)
		data = res.json()
		_tokens[self.s['client_id']] = (data['access_token'], time.time() + int(data.get('expires_in') or 3600) - 60)
		return data['access_token']

	def _call(self, method: str, url: str, **kw) -> httpx.Response:
		for attempt in (0, 1):
			headers = {**kw.pop('headers', {}), 'Authorization': f'Bearer {self._token(force=attempt == 1)}'}
			try:
				with _client() as c:
					res = c.request(method, url, headers=headers, **kw)
			except httpx.HTTPError as ex:
				raise _unreachable('Google Drive', ex)
			if res.status_code != 401:
				return res
			kw['headers'] = {k: v for k, v in headers.items() if k != 'Authorization'}
		return res

	def _check(self, res: httpx.Response, what: str) -> httpx.Response:
		if res.status_code >= 300:
			raise GrocyError(f'Google Drive refused to {what}: {_google_error(res)}', 502)
		return res

	def account(self) -> str | None:
		try:
			res = self._call('GET', DRIVE_ABOUT)
			user = res.json().get('user') or {} if res.status_code == 200 else {}
			return user.get('emailAddress') or user.get('displayName')
		except (GrocyError, ValueError):
			return None

	def folder(self) -> str:
		"""The Backup folder's id, in the Basil folder at the top of the Drive, made when there's none (or it
		went to the trash). The folder from before 0.8.15, "Basil backups" at the top, moves there with its
		backups, so they're still pruned."""
		folder_id = self.s.get('folder_id')
		if folder_id:
			res = self._call('GET', f'{DRIVE_FILES}/{quote(folder_id)}', params={'fields': 'id,name,parents,trashed'})
			found = res.json() if res.status_code == 200 else {}
			if found and not found.get('trashed'):
				if found.get('name') != DRIVE_FOLDER:
					params = {'addParents': self._parent(), 'fields': 'id'}
					if found.get('parents'):
						params['removeParents'] = ','.join(found['parents'])
					self._check(self._call('PATCH', f'{DRIVE_FILES}/{quote(folder_id)}', params=params,
						json={'name': DRIVE_FOLDER}), f'move the backups to {DRIVE_FOLDER_NAME}')
				return folder_id
		res = self._check(self._call('POST', DRIVE_FILES, params={'fields': 'id'},
			json={'name': DRIVE_FOLDER, 'mimeType': FOLDER_MIME, 'parents': [self._parent()]}), f'make the {DRIVE_FOLDER_NAME} folder')
		folder_id = res.json()['id']
		self.s['folder_id'] = folder_id
		current = raw(self.config)
		if current and current.get('type') == 'gdrive' and current.get('client_id') == self.s['client_id']:
			self.config.save_server_settings({'backup_cloud': {**current, 'folder_id': folder_id}})
		return folder_id

	def _parent(self) -> str:
		"""The Basil folder at the top of the Drive: one this server made before, or a new one. (drive.file
		sees only folders it made, so a Basil folder made by hand is another folder.)"""
		q = f"name = '{DRIVE_PARENT}' and mimeType = '{FOLDER_MIME}' and 'root' in parents and trashed = false"
		found = self._check(self._call('GET', DRIVE_FILES, params={'q': q, 'fields': 'files(id)', 'pageSize': '1'}),
			f'find the {DRIVE_PARENT} folder').json().get('files') or []
		if found:
			return found[0]['id']
		return self._check(self._call('POST', DRIVE_FILES, params={'fields': 'id'},
			json={'name': DRIVE_PARENT, 'mimeType': FOLDER_MIME}), f'make the {DRIVE_PARENT} folder').json()['id']

	def test(self) -> str:
		self.folder()
		account = self.s.get('account')
		return f'Connected to Google Drive{" as " + account if account else ""}; backups go in its "{DRIVE_FOLDER_NAME}" folder.'

	def upload(self, path: Path, name: str):
		folder = self.folder()
		size = path.stat().st_size
		res = self._check(self._call('POST', DRIVE_UPLOAD, json={'name': name, 'parents': [folder]},
			headers={'X-Upload-Content-Type': 'application/zip', 'X-Upload-Content-Length': str(size)}), 'start the upload')
		location = res.headers.get('location')
		if not location:
			raise GrocyError('Google Drive gave no address to upload to', 502)
		with open(path, 'rb') as f:
			try:
				with _client() as c:
					put = c.put(location, content=f, headers={'Content-Type': 'application/zip', 'Content-Length': str(size),
						'Authorization': f'Bearer {self._token()}'})
			except httpx.HTTPError as ex:
				raise _unreachable('Google Drive', ex)
		self._check(put, 'take the backup')

	def list(self, prefix: str) -> list[dict]:
		folder = self.folder()
		out, page = [], None
		while True:
			params = {'q': f"'{folder}' in parents and trashed = false", 'fields': 'nextPageToken,files(id,name,createdTime)',
				'orderBy': 'name desc', 'pageSize': '1000', **({'pageToken': page} if page else {})}
			data = self._check(self._call('GET', DRIVE_FILES, params=params), 'list the backups').json()
			out += [f for f in data.get('files', []) if f.get('name', '').startswith(prefix)]
			page = data.get('nextPageToken')
			if not page:
				return out

	def prune(self, prefix: str, keep: int) -> list[str]:
		files = sorted(self.list(prefix), key=lambda f: f['name'], reverse=True)
		removed = []
		for f in files[keep:]:
			self._check(self._call('PATCH', f'{DRIVE_FILES}/{quote(f["id"])}', json={'trashed': True}), 'trash an old backup')
			removed.append(f['name'])
		return removed


# ------------------------------------------------------------------ WebDAV

class WebDav:
	label = 'WebDAV'

	def __init__(self, settings: dict):
		self.s = settings
		self.url = settings['url']
		self.label = f'WebDAV ({urlsplit(self.url).hostname})'

	def _request(self, method: str, url: str, **kw) -> httpx.Response:
		auth = (self.s['username'] or '', self.s['password'] or '') if self.s.get('username') or self.s.get('password') else None
		try:
			with _client() as c:
				res = c.request(method, url, auth=auth, **kw)
		except httpx.HTTPError as ex:
			raise _unreachable('The WebDAV server', ex)
		if res.status_code == 401:
			raise GrocyError('The WebDAV server refused the username or password', 502)
		return res

	def _ensure_folder(self):
		res = self._request('PROPFIND', self.url, headers={'Depth': '0'})
		if res.status_code == 404:
			made = self._request('MKCOL', self.url)
			if made.status_code not in (201, 405):
				raise GrocyError(f'The WebDAV folder doesn\'t exist and couldn\'t be made ({made.status_code})', 502)
		elif res.status_code >= 300 and res.status_code != 207:
			raise GrocyError(f'The WebDAV server answered {res.status_code} for the folder', 502)

	def test(self) -> str:
		self._ensure_folder()
		return f'Connected to {urlsplit(self.url).hostname}; backups go in {unquote(urlsplit(self.url).path)}.'

	def upload(self, path: Path, name: str):
		self._ensure_folder()
		with open(path, 'rb') as f:
			res = self._request('PUT', self.url + quote(name), content=f,
				headers={'Content-Type': 'application/zip', 'Content-Length': str(path.stat().st_size)})
		if res.status_code not in (200, 201, 204):
			raise GrocyError(f'The WebDAV server refused the backup ({res.status_code})', 502)

	def list(self, prefix: str) -> list[str]:
		res = self._request('PROPFIND', self.url, headers={'Depth': '1', 'Content-Type': 'application/xml'},
			content=b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>')
		if res.status_code != 207:
			raise GrocyError(f'The WebDAV server couldn\'t list the folder ({res.status_code})', 502)
		try:
			root = ET.fromstring(res.content)
		except ET.ParseError:
			raise GrocyError('The WebDAV server\'s list of the folder couldn\'t be read', 502)
		names = []
		for href in root.iter('{DAV:}href'):
			name = unquote((href.text or '').rstrip('/').rsplit('/', 1)[-1])
			if name.startswith(prefix) and name.endswith('.zip'):
				names.append(name)
		return names

	def prune(self, prefix: str, keep: int) -> list[str]:
		names = sorted(set(self.list(prefix)), reverse=True)
		removed = []
		for name in names[keep:]:
			res = self._request('DELETE', self.url + quote(name))
			if res.status_code not in (200, 204, 404):
				raise GrocyError(f'The WebDAV server wouldn\'t delete an old backup ({res.status_code})', 502)
			removed.append(name)
		return removed
