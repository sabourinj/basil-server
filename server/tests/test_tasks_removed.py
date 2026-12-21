"""Migration 9019: Basil has no Tasks (Chores do their job), so grocy's tables for them go, rows and all, with
their custom fields, grocy's permissions for them, their module levels and their user settings."""

import sqlite3

import pytest
from fastapi.testclient import TestClient

from basil_server import db as db_module
from basil_server.app import create_app
from basil_server.config import Config
from basil_server.db import Database, migrate

from conftest import Api


@pytest.fixture
def before_9019(tmp_path, monkeypatch):
	"""A database migrated up to 9019 but not through it, as an existing install has it."""
	config = Config(tmp_path / 'data')
	monkeypatch.setattr(db_module, 'PHP_MIGRATIONS', db_module.PHP_MIGRATIONS - {9019})
	migrate(config)
	monkeypatch.undo()
	return config


def _sql(config, sql, params=()):
	con = sqlite3.connect(config.db_path)
	con.row_factory = sqlite3.Row
	try:
		return [dict(r) for r in con.execute(sql, params).fetchall()]
	finally:
		con.close()


def test_drops_tasks_and_everything_about_them(before_9019):
	config = before_9019
	db = Database(config.db_path)
	try:
		with db.transaction():
			category = db.insert('task_categories', {'name': 'House'})
			fridge = db.insert('tasks', {'name': 'Clean the fridge', 'due_date': '2026-12-21', 'category_id': category})
			db.insert('tasks', {'name': 'Call the plumber', 'done': 1, 'done_timestamp': '2026-12-01 10:00:00'})
			field = db.insert('userfields', {'entity': 'tasks', 'name': 'room', 'caption': 'Room', 'type': 'text-single-line'})
			db.insert('userfield_values', {'field_id': field, 'object_id': str(fridge), 'value': 'Kitchen'})
			kept = db.insert('userfields', {'entity': 'chores', 'name': 'room', 'caption': 'Room', 'type': 'text-single-line'})
			db.insert('userfield_values', {'field_id': kept, 'object_id': '1', 'value': 'Garage'})
			db.insert('users', {'username': 'kim', 'password': 'x'})
			kim = db.scalar("SELECT id FROM users WHERE username = 'kim'")
			for name in ('TASKS', 'TASKS_MARK_COMPLETED', 'CHORES'):
				db.insert('user_permissions', {'user_id': kim, 'permission_id':
					db.scalar('SELECT id FROM permission_hierarchy WHERE name = ?', [name])})
			db.insert('basil_module_access', {'user_id': kim, 'module': 'tasks', 'access': 'none'})
			db.insert('basil_module_access', {'user_id': kim, 'module': 'chores', 'access': 'view'})
			db.insert('user_settings', {'user_id': kim, 'key': 'tasks_due_soon_days', 'value': '3'})
			db.insert('user_settings', {'user_id': kim, 'key': 'calendar_color_tasks', 'value': '#000000'})
			db.insert('user_settings', {'user_id': kim, 'key': 'chores_due_soon_days', 'value': '3'})
	finally:
		db.close()

	assert migrate(config) == 1

	names = {r['name'] for r in _sql(config, "SELECT name FROM sqlite_master WHERE type IN ('table', 'view', 'trigger')")}
	assert not names & {'tasks', 'task_categories', 'tasks_current'}
	assert _sql(config, "SELECT * FROM permission_hierarchy WHERE name LIKE 'TASKS%'") == []
	assert [r['name'] for r in _sql(config, '''SELECT p.name FROM user_permissions u
		JOIN permission_hierarchy p ON p.id = u.permission_id JOIN users s ON s.id = u.user_id WHERE s.username = 'kim' ''')] == ['CHORES']
	assert [r['module'] for r in _sql(config, 'SELECT module FROM basil_module_access')] == ['chores']
	assert [r['entity'] for r in _sql(config, 'SELECT entity FROM userfields')] == ['chores']
	assert [r['value'] for r in _sql(config, 'SELECT value FROM userfield_values')] == ['Garage']
	assert [r['key'] for r in _sql(config, 'SELECT key FROM user_settings')] == ['chores_due_soon_days']

	client = TestClient(create_app(config))
	client.__enter__()
	try:
		api = Api(client, (config.data_dir / 'initial-api-key.txt').read_text().strip())
		# grocy's routes for tasks are gone, and clients that know grocy are told to hide them
		api.get('/tasks', expect=404)
		api.post('/tasks/1/complete', {}, expect=404)
		api.get('/objects/tasks', expect=400)
		api.get('/objects/task_categories', expect=400)
		assert api.get('/system/config')['FEATURE_FLAG_TASKS'] is False
		assert 'tasks_due_soon_days' not in api.get('/user/settings')
		# ...and the admin page has no Tasks module to give access to
		levels = {m['key'] for m in api.get(f'/admin/users/{kim}/modules')['modules']}
		assert 'tasks' not in levels and 'chores' in levels
		# ...nor anything about tasks in the API's description
		spec = api.get('/openapi/specification')
		assert not [p for p in spec['paths'] if p.startswith('/tasks')]
	finally:
		client.__exit__(None, None, None)


def test_no_tasks_is_fine(before_9019):
	assert migrate(before_9019) == 1
	assert _sql(before_9019, "SELECT name FROM sqlite_master WHERE name IN ('tasks', 'task_categories', 'tasks_current')") == []


def test_tasks_flag_stays_off_whatever_the_settings_say(tmp_path, monkeypatch):
	monkeypatch.setenv('GROCY_FEATURE_FLAG_TASKS', 'true')
	assert Config(tmp_path / 'data')['FEATURE_FLAG_TASKS'] is False
	assert Config(tmp_path / 'other', overrides={'FEATURE_FLAG_TASKS': True})['FEATURE_FLAG_TASKS'] is False
