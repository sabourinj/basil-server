"""The database viewer: /database and /api/admin/db/..., read-only, ADMIN only, secrets hidden."""

import pytest

from basil_server.db import Database
from basil_server.services.db_viewer import SECRET_COLUMNS

from test_web import session_api


@pytest.fixture
def admin(client):
	return session_api(client)


def _add_products(api, *names):
	for name in names:
		api.post('/objects/products', {'name': name, 'location_id': 1, 'qu_id_purchase': 1, 'qu_id_stock': 1})


def test_page_is_served(client):
	page = client.get('/database')
	assert page.status_code == 200 and page.headers['content-type'].startswith('text/html')
	assert page.headers['x-frame-options'] == 'SAMEORIGIN'
	# Relative API paths, so it works under Home Assistant's ingress path
	assert "fetch('api/' + path" in page.text and "'/api/" not in page.text
	# The admin page opens it in its own tab
	index = client.get('/', headers={'Accept': 'text/html'}).text
	assert 'href="database" target="_blank"' in index


def test_only_admins(admin, client):
	admin.post('/users', {'username': 'kim', 'password': 'kimkimkim'}, expect=204)
	kim_id = next(u['id'] for u in admin.get('/users') if u['username'] == 'kim')
	admin.put(f'/users/{kim_id}/permissions', {'permissions': []})
	kim = session_api(client, 'kim', 'kimkimkim')
	kim.get('/admin/db/tables', expect=403)
	kim.get('/admin/db/tables/products', expect=403)
	kim.post('/admin/db/sql', {'sql': 'SELECT 1'}, expect=403)
	assert client.get('/api/admin/db/tables').status_code == 401
	assert client.post('/api/admin/db/sql', json={'sql': 'SELECT 1'}).status_code == 401


def test_lists_tables_and_views(admin):
	objects = {o['name']: o for o in admin.get('/admin/db/tables')}
	assert objects['products']['type'] == 'table' and objects['products']['rows'] == 0
	assert objects['stock_current']['type'] == 'view' and 'rows' not in objects['stock_current']
	assert not any(name.startswith('sqlite_') for name in objects)
	columns = {c['name']: c for c in objects['users']['columns']}
	assert columns['id']['pk'] and columns['password']['hidden'] and not columns['username']['hidden']
	assert {c['name'] for c in objects['api_keys']['columns'] if c['hidden']} == {'api_key'}


def test_secret_columns_exist(config, client):
	"""The hidden columns must name real columns, or a renamed one would show."""
	db = Database(config.db_path)
	try:
		for table, column in SECRET_COLUMNS:
			assert column in db.columns(table), (table, column)
	finally:
		db.close()


def test_browse_pages_sorts_and_filters(admin, api):
	_add_products(api, 'Milk', 'Bread', 'Oat milk', 'Apples')
	page = admin.get('/admin/db/tables/products?limit=2')
	assert page['total'] == 4 and page['limit'] == 2 and page['offset'] == 0 and len(page['rows']) == 2
	names = [c['name'] for c in page['columns']]
	i = names.index('name')
	assert [r[i] for r in page['rows']] == ['Milk', 'Bread']  # by rowid

	page = admin.get('/admin/db/tables/products?order=name:desc&offset=1&limit=2')
	assert [r[i] for r in page['rows']] == ['Milk', 'Bread']

	page = admin.get('/admin/db/tables/products?search=MILK&order=name:asc')
	assert page['total'] == 2 and [r[i] for r in page['rows']] == ['Milk', 'Oat milk']

	page = admin.get('/admin/db/tables/products?query[]=name~ilk&query[]=name!=Milk')
	assert [r[i] for r in page['rows']] == ['Oat milk']

	# Views browse the same way
	view = admin.get('/admin/db/tables/quantity_unit_conversions_resolved?limit=1')
	assert view['type'] == 'view'

	admin.get('/admin/db/tables/nope', expect=404)
	admin.get('/admin/db/tables/sqlite_master', expect=404)
	admin.get('/admin/db/tables/products?order=nope:asc', expect=400)
	admin.get('/admin/db/tables/products?order=name:sideways', expect=400)
	admin.get('/admin/db/tables/products?query[]=nope=1', expect=400)
	admin.get('/admin/db/tables/products?search=%25', expect=200)  # % and _ are literal in searches


def test_secrets_never_show(admin, config):
	key = (config.data_dir / 'initial-api-key.txt').read_text().strip()

	users = admin.get('/admin/db/tables/users')
	i = [c['name'] for c in users['columns']].index('password')
	assert users['rows'] and all(r[i] is None for r in users['rows'])
	keys = admin.get('/admin/db/tables/api_keys')
	assert key not in str(keys['rows'])
	sessions = admin.get('/admin/db/tables/sessions')
	j = [c['name'] for c in sessions['columns']].index('token_hash')
	assert sessions['rows'] and all(r[j] is None for r in sessions['rows'])

	# Searching or filtering on a secret finds nothing
	assert admin.get('/admin/db/tables/api_keys?search=' + key[:12])['total'] == 0
	assert admin.get(f'/admin/db/tables/api_keys?query[]=api_key={key}')['total'] == 0

	# Nor through SQL, however it's asked
	for sql in (
		'SELECT password FROM users',
		'SELECT * FROM api_keys',
		'SELECT u.username, u.password AS p FROM users u JOIN api_keys k ON k.user_id = u.id',
		'SELECT (SELECT api_key FROM api_keys LIMIT 1) AS k',
		'SELECT token_hash FROM sessions',
		'WITH k AS (SELECT api_key || \'\' AS x FROM api_keys) SELECT x FROM k',
		'SELECT substr(password, 1, 10) FROM users',
	):
		r = admin.post('/admin/db/sql', {'sql': sql})
		assert key not in str(r['rows']) and '$2y$' not in str(r['rows']) and '$argon' not in str(r['rows']), sql
	assert admin.post('/admin/db/sql', {'sql': "SELECT COUNT(*) FROM api_keys WHERE api_key = '" + key + "'"})['rows'] == [[0]]


def test_sql(admin, api):
	_add_products(api, 'Milk', 'Bread')
	r = admin.post('/admin/db/sql', {'sql': 'SELECT name, id * 2 AS twice FROM products ORDER BY name'})
	assert r['columns'] == ['name', 'twice'] and r['rows'] == [['Bread', 4], ['Milk', 2]] and not r['truncated']
	# Empty strings stay empty strings, unlike the API's NULL_EMPTY_STRING
	assert admin.post('/admin/db/sql', {'sql': "SELECT '' AS e, NULL AS n, x'00ff' AS b"})['rows'] == [
		['', None, {'blob': 2, 'hex': '00ff'}]]
	assert admin.post('/admin/db/sql', {'sql': 'PRAGMA table_info(products)'})['rows']
	# grocy's functions, which its views use
	assert admin.post('/admin/db/sql', {'sql': "SELECT ceil(1.2), regexp('m.lk', 'milk')"})['rows'] == [[2, 1]]

	many = admin.post('/admin/db/sql', {'sql': 'WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n '
		'WHERE i < 5000) SELECT i FROM n'})
	assert len(many['rows']) == 1000 and many['truncated']


def test_sql_is_read_only(admin, api):
	_add_products(api, 'Milk')
	for sql in (
		"UPDATE products SET name = 'Gone'",
		'DELETE FROM products',
		"INSERT INTO locations (name) VALUES ('x')",
		'DROP TABLE products',
		'CREATE TABLE x (a)',
		"ATTACH DATABASE 'other.db' AS other",
		'PRAGMA query_only = 0',
		'PRAGMA journal_mode = DELETE',
		'BEGIN',
		'VACUUM',
		"SELECT 1; UPDATE products SET name = 'Gone'",
	):
		res = admin.post('/admin/db/sql', {'sql': sql}, expect=400)
		assert res['error_message'], sql
	assert [p['name'] for p in api.get('/objects/products')] == ['Milk']
	assert admin.post('/admin/db/sql', {'sql': '  '}, expect=400)['error_message'] == 'Type a query'
	assert 'syntax error' in admin.post('/admin/db/sql', {'sql': 'SELEKT 1'}, expect=400)['error_message']


def test_sql_time_limit(admin, monkeypatch):
	from basil_server.services import db_viewer
	monkeypatch.setattr(db_viewer, 'SQL_SECONDS', 0.2)
	res = admin.post('/admin/db/sql', {'sql': 'WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n) '
		'SELECT COUNT(*) FROM n'}, expect=400)
	assert 'stopped' in res['error_message']
