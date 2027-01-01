import json
import re
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from basil_server.apidoc import BASIL_PREFIXES, build_spec
from basil_server.app import create_app
from basil_server.config import Config
from basil_server.db import migrate


def _basil_schemas(spec: dict) -> set[str]:
	"""The component schemas Basil's own operations use, and the ones those refer to."""
	refs = re.compile(r'#/components/schemas/([A-Za-z0-9_.-]+)')
	todo = set()
	for path, item in spec['paths'].items():
		if path.startswith(('/basil/', '/admin/')):
			todo |= set(refs.findall(json.dumps(item)))
	seen = set()
	while todo:
		name = todo.pop()
		if name in seen or name not in spec['components']['schemas']:
			continue
		seen.add(name)
		todo |= set(refs.findall(json.dumps(spec['components']['schemas'][name])))
	return seen


class SpecCheck:
	"""Checks what Basil's own routes (/api/basil, /api/admin) answer in the tests against the API description
	(basil_server/apidoc.py), so it can't drift from what the server does: a successful response must match
	its documented schema, an error must be a documented one, and a request that succeeded must match its
	documented body. Gemini's routes pass Google's answers on, so only their status is checked."""

	_spec = None
	_ops = None

	@classmethod
	def load(cls, app):
		if cls._spec is None:
			cls._spec = build_spec(app)
			cls._basil = set(_basil_schemas(cls._spec))
			cls._ops = []
			for path, item in cls._spec['paths'].items():
				if not path.startswith(('/basil/', '/admin/')):
					continue
				pattern = re.sub(r'\\\{[^}]*\\\}', '[^/]+', re.escape('/api' + path))
				if path.startswith('/basil/gemini/') or path.startswith('/basil/lookup/') or path.startswith('/basil/items/by-code/'):
					pattern = pattern[:pattern.rfind('[^/]+')] + '.+'  # the last parameter is a path
				for method, op in item.items():
					cls._ops.append((method.upper(), re.compile(pattern + '$'), path, op))

	_validators: dict = {}

	@classmethod
	def _validate(cls, schema: dict, value, what: str):
		key = json.dumps(schema, sort_keys=True)
		validator = cls._validators.get(key)
		if validator is None:
			# Only Basil's own schemas, so $refs resolve without walking grocy's hundreds
			components = {'schemas': {k: v for k, v in cls._spec['components']['schemas'].items() if k in cls._basil}}
			validator = cls._validators[key] = Draft202012Validator({**schema, 'components': components})
		errors = sorted(validator.iter_errors(value), key=lambda e: list(e.path))
		assert not errors, f'{what} does not match the API description: ' + '; '.join(
			f"{'/'.join(map(str, e.path)) or '(top)'}: {e.message}" for e in errors[:5])

	@classmethod
	def check(cls, method: str, url: str, request_json, res):
		path = url.split('?', 1)[0]
		path = re.sub(r'^https?://[^/]+', '', path)
		if not path.startswith(BASIL_PREFIXES) or method == 'OPTIONS':
			return
		found = [(p, op) for m, rx, p, op in cls._ops if m == method and rx.match(path)]
		assert found, f'{method} {path} is not in the API description (basil_server/apidoc.py)'
		spec_path, op = found[0]
		what = f'{method} {spec_path} -> {res.status_code}'
		documented = op.get('responses', {}).get(str(res.status_code))
		if spec_path.startswith('/basil/gemini/'):
			return
		assert documented is not None, f'{what} is an undocumented response: {res.text[:200]}'
		schema = documented.get('content', {}).get('application/json', {}).get('schema')
		if schema and res.content:
			cls._validate(schema, res.json(), what)
		body = op.get('requestBody', {}).get('content', {}).get('application/json', {}).get('schema')
		if body and res.status_code < 300 and isinstance(request_json, dict):
			cls._validate(body, request_json, f'The request body of {method} {spec_path}')


class CheckedClient(TestClient):
	"""A TestClient whose answers from Basil's own routes are checked against the API description."""

	def request(self, method, url, *args, **kw):
		res = super().request(method, url, *args, **kw)
		body = kw.get('json')
		if body is None and kw.get('content'):
			try:
				body = json.loads(kw['content'])
			except (TypeError, ValueError):
				body = None
		SpecCheck.load(self.app)
		SpecCheck.check(method.upper(), str(url), body, res)
		return res


class Api:
	"""A test client that sends the API key and returns parsed JSON."""

	def __init__(self, client: TestClient, key: str):
		self.client = client
		self.key = key

	def _call(self, method, path, json=None, expect=None, **kw):
		headers = kw.pop('headers', {})
		if self.key:
			headers.setdefault('GROCY-API-KEY', self.key)
		res = self.client.request(method, '/api' + path, json=json, headers=headers, **kw)
		if expect is not None:
			assert res.status_code == expect, f'{method} {path} -> {res.status_code}: {res.text}'
		return res

	def get(self, path, expect=200, **kw):
		res = self._call('GET', path, expect=expect, **kw)
		return res.json() if res.content else None

	def post(self, path, json=None, expect=200, **kw):
		res = self._call('POST', path, json=json if json is not None else {}, expect=expect, **kw)
		return res.json() if res.content else None

	def put(self, path, json=None, expect=204, **kw):
		res = self._call('PUT', path, json=json if json is not None else {}, expect=expect, **kw)
		return res.json() if res.content else None

	def delete(self, path, expect=204, **kw):
		res = self._call('DELETE', path, expect=expect, **kw)
		return res.json() if res.content else None


@pytest.fixture(scope='session')
def migrated_db(tmp_path_factory) -> Path:
	"""A database with every migration applied, made once per test run (once per worker under xdist).
	Migrating from nothing takes seconds, mostly one commit per migration, so each test's database starts as
	a copy of this one instead. It has no API key: bootstrap adds one for each test, and still runs migrate(),
	which finds nothing left to do but the migration that always runs. Tests that make their own Config still
	migrate from nothing, as do the ones that check migrations themselves."""
	config = Config(tmp_path_factory.mktemp('template') / 'data')
	assert migrate(config) > 0
	assert not (config.data_dir / 'initial-api-key.txt').exists()
	return config.db_path


@pytest.fixture
def config(tmp_path, migrated_db):
	config = Config(tmp_path / 'data')
	config.data_dir.mkdir(parents=True)
	shutil.copyfile(migrated_db, config.db_path)
	return config


@pytest.fixture
def client(config):
	app = create_app(config)
	with CheckedClient(app) as c:
		yield c


@pytest.fixture
def api(client, config) -> Api:
	key = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	return Api(client, key)


@pytest.fixture
def product(api):
	"""A product with a barcode, in the default Fridge location, counted in Pieces."""
	loc = api.get('/objects/locations')[0]['id']
	qu = api.get('/objects/quantity_units')[0]['id']
	pid = api.post('/objects/products', {
		'name': 'Milk', 'location_id': loc, 'qu_id_purchase': qu, 'qu_id_stock': qu,
		'qu_id_consume': qu, 'qu_id_price': qu, 'min_stock_amount': 2, 'default_best_before_days': 7,
	})['created_object_id']
	api.post('/objects/product_barcodes', {'product_id': pid, 'barcode': '4006381333931'})
	return {'id': pid, 'location_id': loc, 'qu_id': qu}
