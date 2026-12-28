"""Per-user module permissions: None, View, Edit or Manage for each module and custom entity
(services/module_access.py, migration 9006)."""
import sqlite3

from basil_server import db as dbmod
from conftest import Api


def _user(api, client, name='sam'):
	"""A new user (not an admin, Edit everywhere) and an API client signed in as them."""
	api.post('/users', {'username': name, 'password': name * 3, 'first_name': name.title()}, expect=204)
	uid = [u for u in api.get('/users') if u['username'] == name][0]['id']
	key = api.post('/admin/api-keys', {'user_id': uid, 'description': 'test'})['api_key']
	return uid, Api(client, key)


def _set(api, uid, **levels):
	return api.put(f'/admin/users/{uid}/modules', {'modules': levels}, expect=200)


def test_new_users_get_edit_and_are_not_admins(api, client):
	uid, sam = _user(api, client)
	got = api.get(f'/admin/users/{uid}/modules')
	assert got['is_admin'] is False
	assert {m['access'] for m in got['modules']} == {'edit'}
	assert [m['key'] for m in got['modules']][:2] == ['stock', 'shopping_list']
	assert 'calendar' not in [m['key'] for m in got['modules']]  # switched off on this server
	assert not {'batteries', 'equipment'} & {m['key'] for m in got['modules']}  # not modules at all (9014)
	me = sam.get('/basil/me/modules')
	assert me['stock'] == 'edit' and me['chores'] == 'edit'
	# The calendar is switched off on this server
	assert me['calendar'] == 'none' and 'batteries' not in me
	# ...and admins get Manage on everything
	assert set(api.get('/basil/me/modules').values()) == {'manage', 'none'}
	assert 'module_access' in api.get('/system/info')['server']['features']


def test_none_view_edit_manage(api, client, product):
	uid, sam = _user(api, client)
	pid = product['id']

	_set(api, uid, stock='none')
	assert sam.get('/stock', expect=403)['error_message'] == "You don't have access to see Stock"
	sam.get('/objects/stock_log', expect=403)
	assert sam.get('/objects/products')  # the catalog stays readable: recipes and lists name products

	_set(api, uid, stock='view')
	assert sam.get('/stock') == []
	assert sam.post(f'/stock/products/{pid}/add', {'amount': 1}, expect=403)['error_message'] == \
		"You don't have access to change Stock"

	_set(api, uid, stock='edit')
	sam.post(f'/stock/products/{pid}/add', {'amount': 2})
	sam.post(f'/stock/products/{pid}/consume', {'amount': 1})
	# Setting up products and locations takes Manage
	sam.post('/objects/locations', {'name': 'Garage'}, expect=403)
	sam.delete(f'/objects/products/{pid}', expect=403)

	_set(api, uid, stock='manage')
	sam.post('/objects/locations', {'name': 'Garage'})


def test_reshuffling_chore_turns_needs_edit(api, client):
	"""sabourinj/Basil#21: View on Chores can't recalculate whose turn it is; Edit can"""
	uid, sam = _user(api, client)
	_set(api, uid, chores='view')
	sam.post('/chores/executions/calculate-next-assignments', {}, expect=403)
	_set(api, uid, chores='edit')
	sam.post('/chores/executions/calculate-next-assignments', {}, expect=204)


def test_shopping_list_levels(api, client, product):
	uid, sam = _user(api, client)
	_set(api, uid, shopping_list='view')
	assert sam.get('/objects/shopping_list') == []
	sam.post('/objects/shopping_list', {'product_id': product['id'], 'amount': 1}, expect=403)
	_set(api, uid, shopping_list='edit')
	sam.post('/objects/shopping_list', {'product_id': product['id'], 'amount': 1})
	# New lists are setup: Manage
	sam.post('/objects/shopping_lists', {'name': 'Costco'}, expect=403)
	_set(api, uid, shopping_list='none')
	sam.get('/objects/shopping_list', expect=403)


def test_custom_entities(api, client):
	pets = api.post('/objects/userentities', {'name': 'pets', 'caption': 'Pets'})['created_object_id']
	api.post('/objects/userfields', {'entity': 'userentity-pets', 'name': 'species', 'caption': 'Species',
		'type': 'text-single-line'})
	books = api.post('/objects/userentities', {'name': 'books', 'caption': 'Books'})['created_object_id']
	rex = api.post('/objects/userobjects', {'userentity_id': pets})['created_object_id']
	api.post('/objects/userobjects', {'userentity_id': books})
	uid, sam = _user(api, client)
	keys = [m['key'] for m in api.get(f'/admin/users/{uid}/modules')['modules']]
	assert keys[-2:] == [f'entity:{books}', f'entity:{pets}']  # after the modules, by caption

	_set(api, uid, **{f'entity:{pets}': 'none'})
	# A hidden entity is left out of lists, and refused by id
	assert [e['name'] for e in sam.get('/objects/userentities')] == ['books']
	assert [o['userentity_id'] for o in sam.get('/objects/userobjects')] == [books]
	sam.get(f'/objects/userobjects/{rex}', expect=403)
	assert sam.get(f'/userfields/userentity-pets/{rex}', expect=403)['error_message'] == \
		"You don't have access to see Pets"

	_set(api, uid, **{f'entity:{pets}': 'view'})
	assert sam.get(f'/userfields/userentity-pets/{rex}') is not None
	sam.put(f'/userfields/userentity-pets/{rex}', {'species': 'Dog'}, expect=403)
	sam.post('/objects/userobjects', {'userentity_id': pets}, expect=403)

	_set(api, uid, **{f'entity:{pets}': 'edit'})
	sam.put(f'/userfields/userentity-pets/{rex}', {'species': 'Dog'})
	sam.post('/objects/userobjects', {'userentity_id': pets})
	# Moving a row into an entity you can't change is refused too
	_set(api, uid, **{f'entity:{books}': 'view'})
	sam.put(f'/objects/userobjects/{rex}', {'userentity_id': books}, expect=403)
	# Fields are setup: Manage
	field = {'entity': 'userentity-pets', 'name': 'age', 'caption': 'Age', 'type': 'number'}
	sam.post('/objects/userfields', field, expect=403)
	_set(api, uid, **{f'entity:{pets}': 'manage'})
	sam.post('/objects/userfields', field)
	# Making a new entity stays an admin's job
	sam.post('/objects/userentities', {'name': 'cars', 'caption': 'Cars'}, expect=403)

	# A new entity is admin-only until an admin opens it up
	cars = api.post('/objects/userentities', {'name': 'cars', 'caption': 'Cars'})['created_object_id']
	assert {m['key']: m['access'] for m in api.get(f'/admin/users/{uid}/modules')['modules']}[f'entity:{cars}'] == 'none'
	assert 'cars' not in [e['name'] for e in sam.get('/objects/userentities')]
	assert any(e['name'] == 'cars' for e in api.get('/objects/userentities'))
	_set(api, uid, **{f'entity:{cars}': 'edit'})
	assert 'cars' in [e['name'] for e in sam.get('/objects/userentities')]

	# Deleting an entity forgets its levels
	api.delete(f'/objects/userentities/{books}')
	assert f'entity:{books}' not in api.get(f'/admin/users/{uid}/modules')['modules']


def test_the_admin_switch(api, client):
	uid, sam = _user(api, client)
	sam.get(f'/admin/users/{uid}/modules', expect=403)
	sam.put(f'/admin/users/{uid}/modules', {'is_admin': True}, expect=403)

	got = api.put(f'/admin/users/{uid}/modules', {'is_admin': True}, expect=200)
	assert got['is_admin'] and {m['access'] for m in got['modules']} == {'manage'}
	assert sam.get('/admin/users/1/modules')['is_admin'] is True
	# An admin can't take their own admin away...
	assert sam.put(f'/admin/users/{uid}/modules', {'is_admin': False}, expect=400)['error_message'] == \
		"You can't take away your own admin"
	# ...but another admin can, and the levels from before come back
	_set(api, uid, stock='view')
	assert api.put(f'/admin/users/{uid}/modules', {'is_admin': False}, expect=200)['is_admin'] is False
	assert api.get(f'/admin/users/{uid}/modules')['modules'][0] == {'key': 'stock', 'name': 'Stock', 'access': 'view', 'takes_mine': False}
	sam.get('/admin/api-keys')  # their own keys, still

	# Bad input changes nothing
	api.put(f'/admin/users/{uid}/modules', {'modules': {'stock': 'owner'}}, expect=400)
	api.put(f'/admin/users/{uid}/modules', {'modules': {'nope': 'view'}}, expect=400)
	api.put(f'/admin/users/{uid}/modules', {'is_admin': 'yes'}, expect=400)
	api.put('/admin/users/999/modules', {'modules': {}}, expect=404)
	assert api.get(f'/admin/users/{uid}/modules')['modules'][0]['access'] == 'view'

	# Deleting the user forgets their levels
	api.delete(f'/users/{uid}')
	con = sqlite3.connect(client.app.state.config.db_path)
	try:
		assert con.execute('SELECT COUNT(*) FROM basil_module_access WHERE user_id = ?', [uid]).fetchone()[0] == 0
	finally:
		con.close()


def test_grocy_permissions_set_the_levels(api, client):
	"""A client that still sets grocy's permissions (grocy's own page) gets the nearest levels."""
	uid, sam = _user(api, client)
	perms = {p['name']: p['id'] for p in api.get('/objects/permission_hierarchy')}
	api.put(f'/users/{uid}/permissions', {'permissions': [perms['STOCK_CONSUME'], perms['CHORES']]})
	levels = {m['key']: m['access'] for m in api.get(f'/admin/users/{uid}/modules')['modules']}
	assert levels['stock'] == 'edit' and levels['chores'] == 'edit' and levels['recipes'] == 'view'
	assert 'tasks' not in levels  # Basil has no Tasks (migration 9019)
	api.put(f'/users/{uid}/permissions', {'permissions': [perms['STOCK'], perms['MASTER_DATA_EDIT']]})
	levels = {m['key']: m['access'] for m in api.get(f'/admin/users/{uid}/modules')['modules']}
	assert levels['stock'] == 'manage' and levels['recipes'] == 'view'


def test_migration_keeps_what_grocy_allowed(tmp_path):
	"""Migration 9006 on a database from before it: each user's levels come from their grocy permissions."""
	from basil_server.config import Config
	from basil_server.services import module_access

	config = Config(tmp_path / 'd')
	dbmod.migrate(config)
	db = dbmod.Database(config.db_path)
	with db.transaction():
		db.execute("INSERT INTO users (username, password) VALUES ('kim', 'x'), ('lee', 'x')")
		kim, lee = [r['id'] for r in db.query("SELECT id FROM users WHERE username IN ('kim', 'lee') ORDER BY username")]
		perm = lambda name: db.scalar('SELECT id FROM permission_hierarchy WHERE name = ?', [name])
		db.execute('INSERT INTO user_permissions (user_id, permission_id) VALUES (?, ?), (?, ?)',
			[kim, perm('SHOPPINGLIST_ITEMS_ADD'), lee, perm('ADMIN')])
		for old in ('TRIGGER basil_module_access_user_delete', 'TRIGGER basil_module_access_entity_delete',
				'TABLE basil_module_access'):
			db.execute('DROP ' + old)  # as before 9006
		module_access.migrate_9006(db)
	assert module_access.levels(db, kim)['shopping_list'] == 'edit'
	assert module_access.levels(db, kim)['stock'] == 'view'
	assert module_access.stored(db, lee) == {}  # an admin needs no levels
	db.close()


def test_each_user_keeps_their_own_menu_order(api, client):
	"""/basil/me/nav: the menu's order follows the user to every app (migration 9010)."""
	uid, sam = _user(api, client)
	assert 'nav_order' in api.get('/system/info')['server']['features']
	assert sam.get('/basil/me/nav') == {'items': []}
	order = ['shop', 'scan', 'entity/3', 'recipes']
	assert sam.put('/basil/me/nav', {'items': order + ['shop']}, expect=200) == {'items': order}
	assert sam.get('/basil/me/nav') == {'items': order}
	assert api.get('/basil/me/nav') == {'items': []}  # admin's own is untouched
	assert api.get('/basil/me/nav', headers={'BASIL-ACT-AS': str(uid)}) == {'items': order}
	sam.put('/basil/me/nav', {'items': 'shop'}, expect=400)
	sam.put('/basil/me/nav', {'items': ['x' * 65]}, expect=400)
	sam.put('/basil/me/nav', {'items': [3]}, expect=400)
	assert sam.put('/basil/me/nav', {'items': []}, expect=200) == {'items': []}
	assert sam.get('/basil/me/nav') == {'items': []}
	sam.put('/basil/me/nav', {'items': order}, expect=200)
	api.delete(f'/users/{uid}', expect=204)
	from basil_server.db import Database
	db = Database(client.app.state.config.db_path)
	assert db.scalar('SELECT COUNT(*) FROM basil_user_preferences WHERE user_id = ?', [uid]) == 0
	db.close()


def test_each_user_keeps_their_own_start_screen(api, client):
	"""/basil/me/start: the screen every app opens to follows the user (migration 9011)."""
	uid, sam = _user(api, client)
	assert 'start_screen' in api.get('/system/info')['server']['features']
	assert sam.get('/basil/me/start') == {'screen': None}
	assert sam.put('/basil/me/start', {'screen': ' entity/3 '}, expect=200) == {'screen': 'entity/3'}
	assert sam.get('/basil/me/start') == {'screen': 'entity/3'}
	assert api.get('/basil/me/start') == {'screen': None}  # admin's own is untouched
	assert api.get('/basil/me/start', headers={'BASIL-ACT-AS': str(uid)}) == {'screen': 'entity/3'}
	# The menu order and the start screen share a row without clearing each other
	sam.put('/basil/me/nav', {'items': ['shop', 'scan']}, expect=200)
	assert sam.get('/basil/me/start') == {'screen': 'entity/3'}
	sam.put('/basil/me/nav', {'items': []}, expect=200)
	assert sam.get('/basil/me/start') == {'screen': 'entity/3'}
	assert sam.put('/basil/me/start', {'screen': 'chores'}, expect=200) == {'screen': 'chores'}
	assert sam.get('/basil/me/nav') == {'items': []}
	sam.put('/basil/me/start', {'screen': 3}, expect=400)
	sam.put('/basil/me/start', {'screen': 'x' * 65}, expect=400)
	sam.put('/basil/me/start', {'screen': ['stock']}, expect=400)
	assert sam.put('/basil/me/start', {'screen': None}, expect=200) == {'screen': None}
	assert sam.get('/basil/me/start') == {'screen': None}
	assert sam.put('/basil/me/start', {}, expect=200) == {'screen': None}


def test_scan_only_and_ai_for_the_apps(api, client):
	"""/basil/me: what an admin set that the apps follow (migrations 9008 and 9002)."""
	uid, sam = _user(api, client)
	assert 'user_options' in api.get('/system/info')['server']['features']
	assert sam.get('/basil/me') == {'scan_only': False, 'ai_allowed': True}
	got = api.put(f'/admin/users/{uid}/modules', {'scan_only': True}, expect=200)
	assert got['scan_only'] is True
	api.put(f'/admin/users/{uid}/ai', {'allowed': False})
	assert sam.get('/basil/me') == {'scan_only': True, 'ai_allowed': False}
	# Only an admin sets it, and only to true or false
	sam.put(f'/admin/users/{uid}/modules', {'scan_only': False}, expect=403)
	api.put(f'/admin/users/{uid}/modules', {'scan_only': 'yes'}, expect=400)
	assert api.get(f'/admin/users/{uid}/modules')['scan_only'] is True
	# Acting as sam shows sam's
	assert api.get('/basil/me', headers={'BASIL-ACT-AS': str(uid)})['scan_only'] is True


def test_each_user_keeps_their_own_views(api, client):
	"""/basil/me/views: Stock's sort, Chores' view and each list's view follow the user (migration 9013)."""
	uid, sam = _user(api, client)
	assert 'view_prefs' in api.get('/system/info')['server']['features']
	assert sam.get('/basil/me/views') == {'stock_sort': None, 'stock_view': None, 'chores_view': None, 'chores_mine': False, 'plan_days': None, 'entities': {}}
	pets = api.post('/objects/userentities', {'name': 'vpets', 'caption': 'Pets'})['created_object_id']
	saved = sam.put('/basil/me/views', {'stock_sort': 'due', 'chores_view': 'person', 'chores_mine': True, 'entities': {str(pets): 'tiles', '9999': 'list'}}, expect=200)
	assert saved == {'stock_sort': 'due', 'stock_view': None, 'chores_view': 'person', 'chores_mine': True, 'plan_days': None, 'entities': {str(pets): 'tiles'}}
	# A key left out stays; null resets
	got = sam.put('/basil/me/views', {'chores_view': None}, expect=200)
	assert got['stock_sort'] == 'due' and got['chores_mine'] is True and got['chores_view'] is None
	assert sam.put('/basil/me/views', {'entities': {str(pets): None}}, expect=200)['entities'] == {}
	sam.put('/basil/me/views', {'entities': {str(pets): 'list'}}, expect=200)
	# Plan's days to show (migration 9029)
	assert sam.put('/basil/me/views', {'plan_days': 5}, expect=200)['plan_days'] == 5
	# Stock's view, as a list's (migration 9040)
	assert sam.put('/basil/me/views', {'stock_view': 'tiles'}, expect=200)['stock_view'] == 'tiles'
	assert sam.put('/basil/me/views', {'stock_view': None}, expect=200)['stock_view'] is None
	assert sam.get('/basil/me/views')['stock_sort'] == 'due'
	for bad in ({'plan_days': 4}, {'plan_days': '5'}, {'plan_days': True}, {'stock_sort': 'price'}, {'chores_view': 'due'}, {'stock_view': 'table'}, {'chores_mine': 'yes'}, {'entities': {'x': 'list'}}, {'entities': {str(pets): 'table'}}):
		sam.put('/basil/me/views', bad, expect=400)
	# Shares the row with the start screen without clearing it
	sam.put('/basil/me/start', {'screen': 'shop'}, expect=200)
	assert sam.get('/basil/me/views')['stock_sort'] == 'due'
	assert api.get('/basil/me/views') == {'stock_sort': None, 'stock_view': None, 'chores_view': None, 'chores_mine': False, 'plan_days': None, 'entities': {}}  # admin's own
	# Deleting the list drops its view
	api.delete(f'/objects/userentities/{pets}')
	assert sam.get('/basil/me/views')['entities'] == {}


def test_a_service_account_is_not_listed_among_people(api, client):
	"""A device or integration (migration 9026) signs in and works, but no app lists it as a person."""
	sam, _ = _user(api, client)
	scanner, scanner_api = _user(api, client, 'scanner')
	assert api.get(f'/admin/users/{scanner}/modules')['service'] is False
	api.put(f'/admin/users/{scanner}/modules', {'service': True}, expect=200)
	assert api.get(f'/admin/users/{scanner}/modules')['service'] is True
	api.put(f'/admin/users/{scanner}/modules', {'service': 'yes'}, expect=400)

	names = [u['username'] for u in api.get('/users')]
	assert 'sam' in names and 'scanner' not in names
	assert 'scanner' in [u['username'] for u in api.get('/users?include_service=1')]
	# It still works as itself
	assert scanner_api.get('/user')[0]['username'] == 'scanner'

	entity = api.post('/objects/userentities', {'name': 'reading', 'caption': 'Reading'})['created_object_id']
	assert scanner not in [p['id'] for p in api.get(f'/basil/field-log/{entity}')['people']]
	assert sam in [p['id'] for p in api.get(f'/basil/field-log/{entity}')['people']]
	school = [u['id'] for u in api.get('/admin/school-menu')['users']]
	assert sam in school and scanner not in school


def test_anyone_can_list_the_household_people(api, client):
	"""People fields and chores need the household's people, for users who aren't admins too
	(sabourinj/Basil#13); service accounts stay an admin's."""
	uid, sam = _user(api, client)
	names = {u['username'] for u in sam.get('/users')}
	assert 'sam' in names and 'admin' in names
	assert not {'password'} & set(sam.get('/users')[0])
	sam.get('/users?include_service=1', expect=403)
	assert api.get('/users?include_service=1')
	# Changing people is still an admin's
	sam.post('/users', {'username': 'kim', 'password': 'kimkimkim'}, expect=403)
