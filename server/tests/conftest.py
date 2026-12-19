import pytest
from fastapi.testclient import TestClient

from basil_server.app import create_app
from basil_server.config import Config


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


@pytest.fixture
def config(tmp_path, monkeypatch):
	monkeypatch.delenv('BASIL_API_KEY', raising=False)
	return Config(tmp_path / 'data')


@pytest.fixture
def client(config):
	app = create_app(config)
	with TestClient(app) as c:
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
