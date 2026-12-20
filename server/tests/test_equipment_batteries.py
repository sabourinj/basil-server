"""Migration 9014: grocy's equipment and batteries become custom entities and chores, and grocy's tables
for them go."""

import base64
import sqlite3

import pytest
from fastapi.testclient import TestClient

from basil_server import db as db_module
from basil_server.app import create_app
from basil_server.config import Config
from basil_server.db import Database, migrate

from conftest import Api


@pytest.fixture
def before_9014(tmp_path, monkeypatch):
	"""A database migrated up to 9014 but not through it, as an existing install has it."""
	config = Config(tmp_path / 'data')
	monkeypatch.setattr(db_module, 'PHP_MIGRATIONS', db_module.PHP_MIGRATIONS - {9014})
	migrate(config)
	monkeypatch.undo()
	return config


def _sql(config, sql, params=()):
	con = sqlite3.connect(config.db_path)
	con.row_factory = sqlite3.Row
	try:
		cur = con.execute(sql, params)
		out = [dict(r) for r in cur.fetchall()]
		con.commit()
		return out
	finally:
		con.close()


def _api(config):
	client = TestClient(create_app(config))
	client.__enter__()
	key = (config.data_dir / 'initial-api-key.txt').read_text().strip()
	return client, Api(client, key)


def test_converts_equipment_and_batteries(before_9014):
	config = before_9014
	db = Database(config.db_path)
	try:
		with db.transaction():
			drill = db.insert('equipment', {'name': 'Drill', 'description': 'Cordless',
				'instruction_manual_file_name': 'x9_drill.pdf'})
			db.insert('equipment', {'name': 'Ladder'})
			field = db.insert('userfields', {'entity': 'equipment', 'name': 'serial', 'caption': 'Serial', 'type': 'text-single-line'})
			db.insert('userfield_values', {'field_id': field, 'object_id': str(drill), 'value': 'D-42'})
			aa = db.insert('batteries', {'name': 'AA pack', 'used_in': 'Remote', 'charge_interval_days': 14})
			db.insert('batteries', {'name': 'Spare', 'charge_interval_days': 0})
			old = db.insert('batteries', {'name': 'Old', 'charge_interval_days': 7, 'active': 0})
			db.insert('battery_charge_cycles', {'battery_id': aa, 'tracked_time': '2026-12-01 18:00:00'})
			db.insert('battery_charge_cycles', {'battery_id': aa, 'tracked_time': '2026-12-05 18:00:00', 'undone': 1})
			db.insert('battery_charge_cycles', {'battery_id': aa, 'tracked_time': '2026-11-01 18:00:00'})
			# A chore already has the name the battery's would get
			db.insert('chores', {'name': 'Charge AA pack', 'period_type': 'manually'})
			# grocy's permissions and Basil's module levels for them
			db.insert('users', {'username': 'kim', 'password': 'x'})
			kim = db.scalar("SELECT id FROM users WHERE username = 'kim'")
			for name in ('BATTERIES_TRACK_CHARGE_CYCLE', 'EQUIPMENT', 'STOCK'):
				db.insert('user_permissions', {'user_id': kim, 'permission_id':
					db.scalar('SELECT id FROM permission_hierarchy WHERE name = ?', [name])})
			db.insert('basil_module_access', {'user_id': kim, 'module': 'equipment', 'access': 'none'})
	finally:
		db.close()
	manuals = config.storage_path / 'equipmentmanuals'
	manuals.mkdir(parents=True)
	(manuals / 'x9_drill.pdf').write_bytes(b'%PDF drill')

	assert migrate(config) == 1

	names = {r['name'] for r in _sql(config, "SELECT name FROM sqlite_master WHERE type IN ('table', 'view', 'trigger')")}
	assert not names & {'equipment', 'batteries', 'battery_charge_cycles', 'batteries_current', 'cascade_battery_removal'}
	assert _sql(config, "SELECT * FROM permission_hierarchy WHERE name LIKE 'BATTER%' OR name = 'EQUIPMENT'") == []
	assert [r['name'] for r in _sql(config, '''SELECT p.name FROM user_permissions u
		JOIN permission_hierarchy p ON p.id = u.permission_id JOIN users s ON s.id = u.user_id WHERE s.username = 'kim' ''')] == ['STOCK']
	assert _sql(config, "SELECT * FROM basil_module_access WHERE module IN ('equipment', 'batteries')") == []
	assert _sql(config, "SELECT * FROM userfields WHERE entity IN ('equipment', 'batteries')") == []
	# The manual moved to the custom field files
	assert not manuals.exists()

	client, api = _api(config)
	try:
		entities = {e['name']: e for e in api.get('/objects/userentities')}
		assert entities['equipment']['caption'] == 'Equipment' and entities['batteries']['caption'] == 'Batteries'
		items = {o['userfields']['name']: o['userfields'] for o in api.get('/objects/userobjects')}
		assert items['Drill']['description'] == 'Cordless' and items['Drill']['serial'] == 'D-42'
		stored, shown = items['Drill']['manual'].split('_')
		assert base64.b64decode(shown).decode() == 'drill.pdf'
		assert api.client.get('/api/files/userfiles/' + stored, headers={'GROCY-API-KEY': api.key}).content == b'%PDF drill'
		assert items['Ladder']['manual'] is None
		assert items['AA pack']['used_in'] == 'Remote' and items['AA pack']['charge_interval_days'] == '14'
		assert items['AA pack']['last_charged'] == '2026-12-01' and items['AA pack']['charges'] == '2'
		assert items['Spare']['charges'] == '0' and items['Old']['charges'] == '0'

		chores = {c['name']: c for c in api.get('/objects/chores')}
		assert set(chores) == {'Charge AA pack', 'Charge AA pack 2', 'Charge Old'}
		new = chores['Charge AA pack 2']
		assert new['period_type'] == 'daily' and new['period_interval'] == 14 and new['active'] == 1
		assert chores['Charge Old']['active'] == 0  # the battery was switched off in grocy
		assert [r['tracked_time'] for r in api.get('/objects/chores_log')] == ['2026-12-01 18:00:00']
		due = next(c for c in api.get('/chores') if c['chore_id'] == new['id'])
		assert due['next_estimated_execution_time'] == '2026-12-15 18:00:00'

		# New custom entities: no levels stored, so everyone has the default
		kim = next(u['id'] for u in api.get('/users') if u['username'] == 'kim')
		levels = {m['key']: m['access'] for m in api.get(f'/admin/users/{kim}/modules')['modules']}
		assert levels[f"entity:{entities['equipment']['id']}"] == 'edit'
		assert 'equipment' not in levels and 'batteries' not in levels

		# grocy's routes for them are gone, and clients that know grocy are told to hide them
		api.get('/objects/equipment', expect=400)
		api.get('/objects/batteries', expect=400)
		api.get('/batteries', expect=404)
		config_out = api.get('/system/config')
		assert config_out['FEATURE_FLAG_EQUIPMENT'] is False and config_out['FEATURE_FLAG_BATTERIES'] is False
	finally:
		client.__exit__(None, None, None)


def test_no_equipment_or_batteries_means_no_entities(before_9014):
	assert migrate(before_9014) == 1
	assert _sql(before_9014, 'SELECT * FROM userentities') == []
	assert _sql(before_9014, 'SELECT * FROM chores') == []
	assert _sql(before_9014, "SELECT name FROM sqlite_master WHERE name IN ('equipment', 'batteries', 'battery_charge_cycles')") == []


def test_flags_stay_off_whatever_the_settings_say(tmp_path, monkeypatch):
	monkeypatch.setenv('GROCY_FEATURE_FLAG_EQUIPMENT', 'true')
	config = Config(tmp_path / 'data', overrides={'FEATURE_FLAG_BATTERIES': True})
	assert config['FEATURE_FLAG_EQUIPMENT'] is False and config['FEATURE_FLAG_BATTERIES'] is False
