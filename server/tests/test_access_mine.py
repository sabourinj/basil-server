"""Mine, between View and Edit, on Chores and custom entities (services/module_access.py, migration 9038)."""
from basil_server import db as dbmod
from conftest import Api
from test_module_access import _set, _user


def _chore(api, name, **fields):
	body = {'name': name, 'period_type': 'daily', 'period_interval': 1, 'start_date': '2026-01-01 08:00:00',
		'assignment_type': 'no-assignment', **fields}
	return api.post('/objects/chores', body)['created_object_id']


def _assigned(api, chore_id):
	return api.get(f'/chores?query[]=chore_id={chore_id}')[0]['next_execution_assigned_to_user_id']


def test_only_chores_and_lists_take_mine(api, client):
	uid, sam = _user(api, client)
	assert 'access_mine' in api.get('/system/info')['server']['features']
	assert _set(api, uid, chores='mine')
	api.put(f'/admin/users/{uid}/modules', {'modules': {'stock': 'mine'}}, expect=400)
	got = {m['key']: m for m in api.get(f'/admin/users/{uid}/modules')['modules']}
	assert got['chores']['access'] == 'mine' and got['chores']['takes_mine'] is True
	assert got['stock']['takes_mine'] is False
	# Apps from before Mine are told View, which they know; asking with ?mine=1 tells it as it is
	assert sam.get('/basil/me/modules')['chores'] == 'view'
	assert sam.get('/basil/me/modules?mine=1')['chores'] == 'mine'
	assert sam.get('/basil/me/modules?mine=1')['stock'] == 'edit'


def test_mine_checks_off_only_your_own_chores(api, client):
	uid, sam = _user(api, client)
	bea, _ = _user(api, client, 'bea')
	_set(api, uid, chores='mine')
	mine = _chore(api, 'Dishes', assignment_type='in-alphabetical-order', assignment_config=str(uid))
	api.post('/chores/executions/calculate-next-assignments', {'chore_id': mine}, expect=204)
	theirs = _chore(api, 'Laundry', assignment_type='in-alphabetical-order', assignment_config=str(bea))
	api.post('/chores/executions/calculate-next-assignments', {'chore_id': theirs}, expect=204)
	nobody = _chore(api, 'Sweep')
	assert _assigned(api, mine) == uid and _assigned(api, theirs) == bea

	# They see every chore, as with View
	assert len(sam.get('/chores')) == 3
	assert sam.post(f'/chores/{theirs}/execute', {}, expect=403)['error_message'] == 'You can only check off chores assigned to you'
	sam.post(f'/chores/{nobody}/execute', {}, expect=403)
	sam.post(f'/chores/{mine}/execute', {'skipped': True}, expect=403)
	sam.post(f'/chores/{mine}/execute', {'done_by': bea}, expect=403)
	# Done, and done at a time
	done = sam.post(f'/chores/{mine}/execute', {})
	assert done['done_by_user_id'] == uid
	# ...and undone, their own
	sam.post(f'/chores/executions/{done["id"]}/undo', expect=204)
	at = sam.post(f'/chores/{mine}/execute', {'tracked_time': '2026-02-01 09:00:00'})
	assert at['tracked_time'].startswith('2026-02-01')
	other = api.post(f'/chores/{theirs}/execute', {'done_by': bea})
	sam.post(f'/chores/executions/{other["id"]}/undo', expect=403)
	# Nor can they reshuffle whose turn it is (sabourinj/Basil#21)
	sam.post('/chores/executions/calculate-next-assignments', {'chore_id': mine}, expect=403)
	sam.post('/chores/executions/calculate-next-assignments', {}, expect=403)
	# Setting chores up is still Manage's
	sam.put(f'/objects/chores/{mine}', {'name': 'Pots'}, expect=403)
	sam.post('/objects/chores', {'name': 'New', 'period_type': 'daily'}, expect=403)

	# View checks off nothing; Edit checks off anyone's
	_set(api, uid, chores='view')
	sam.post(f'/chores/{mine}/execute', {}, expect=403)
	_set(api, uid, chores='edit')
	sam.post(f'/chores/{theirs}/execute', {})


def _pets(api):
	pets = api.post('/objects/userentities', {'name': 'pets', 'caption': 'Pets'})['created_object_id']
	api.post('/objects/userfields', {'entity': 'userentity-pets', 'name': 'species', 'caption': 'Species',
		'type': 'text-single-line'})
	api.post('/objects/userfields', {'entity': 'userentity-pets', 'name': 'owner', 'caption': 'Owner', 'type': 'user'})
	api.post('/objects/userfields', {'entity': 'userentity-pets', 'name': 'walks', 'caption': 'Walks', 'type': 'number-integral'})
	return pets


def _item(api, entity_id, **values):
	oid = api.post('/objects/userobjects', {'userentity_id': entity_id})['created_object_id']
	if values:
		api.put(f'/userfields/userentity-pets/{oid}', values, expect=204)
	return oid


def test_mine_changes_only_the_items_that_name_you(api, client):
	pets = _pets(api)
	uid, sam = _user(api, client)
	bea, _ = _user(api, client, 'bea')
	_set(api, uid, **{f'entity:{pets}': 'mine'})
	rex = _item(api, pets, species='Dog', owner=str(uid))
	both = _item(api, pets, species='Cat', owner=f'{bea},{uid}')
	tom = _item(api, pets, species='Cat', owner=str(bea))

	# Everything is there to see
	assert len(sam.get('/objects/userobjects')) == 3
	assert sam.get(f'/userfields/userentity-pets/{tom}')['species'] == 'Cat'
	# Their own items change; the people field may be sent back unchanged, in any order
	sam.put(f'/userfields/userentity-pets/{rex}', {'species': 'Puppy', 'owner': str(uid)}, expect=204)
	sam.put(f'/userfields/userentity-pets/{both}', {'species': 'Kitten', 'owner': f'{uid},{bea}'}, expect=204)
	assert api.get(f'/userfields/userentity-pets/{rex}')['species'] == 'Puppy'
	sam.put(f'/objects/userobjects/{rex}', {}, expect=204)
	# ...but not who they name
	assert sam.put(f'/userfields/userentity-pets/{rex}', {'owner': str(bea)}, expect=403)['error_message'] == \
		'Only someone who can edit this list changes who an item names'
	sam.put(f'/userfields/userentity-pets/{rex}', {'owner': ''}, expect=403)
	# Someone else's item doesn't change
	assert sam.put(f'/userfields/userentity-pets/{tom}', {'species': 'Lion'}, expect=403)['error_message'] == \
		'You can only change your own items here: ones that name you'
	sam.put(f'/objects/userobjects/{tom}', {}, expect=403)
	# No adding or deleting, theirs or not
	sam.post('/objects/userobjects', {'userentity_id': pets}, expect=403)
	sam.delete(f'/objects/userobjects/{rex}', expect=403)
	sam.delete(f'/objects/userobjects/{tom}', expect=403)
	# Nor setting the list up
	sam.post('/objects/userfields', {'entity': 'userentity-pets', 'name': 'age', 'caption': 'Age', 'type': 'number'}, expect=403)
	# A label number for their own item, not someone else's
	api.put(f'/objects/userentities/{pets}', {'code_prefix': 'PET'})
	sam.put(f'/basil/items/{rex}/code', {}, expect=200)
	sam.put(f'/basil/items/{tom}/code', {}, expect=403)

	# View changes nothing, Edit anything
	_set(api, uid, **{f'entity:{pets}': 'view'})
	sam.put(f'/userfields/userentity-pets/{rex}', {'species': 'Dog'}, expect=403)
	_set(api, uid, **{f'entity:{pets}': 'edit'})
	sam.put(f'/userfields/userentity-pets/{tom}', {'species': 'Lion', 'owner': str(uid)}, expect=204)


def test_mine_logs_only_on_your_own_items(api, client):
	pets = _pets(api)
	walks = [f for f in api.get('/objects/userfields') if f['name'] == 'walks'][0]['id']
	api.put(f'/objects/userfields/{walks}', {'log': {'unit': 'walks', 'step': 1}})
	uid, sam = _user(api, client)
	bea, _ = _user(api, client, 'bea')
	_set(api, uid, **{f'entity:{pets}': 'mine'})
	rex = _item(api, pets, owner=str(uid))
	tom = _item(api, pets, owner=str(bea))
	entry = sam.post('/basil/field-log', {'field_id': walks, 'object_id': rex, 'amount': 1})
	sam.post('/basil/field-log', {'field_id': walks, 'object_id': tom, 'amount': 1}, expect=403)
	sam.delete(f"/basil/field-log/{entry['entry']['id']}", expect=200)


def test_mine_on_a_list_without_people_is_view(api, client):
	books = api.post('/objects/userentities', {'name': 'books', 'caption': 'Books'})['created_object_id']
	api.post('/objects/userfields', {'entity': 'userentity-books', 'name': 'title', 'caption': 'Title', 'type': 'text-single-line'})
	uid, sam = _user(api, client)
	_set(api, uid, **{f'entity:{books}': 'mine'})
	row = [m for m in api.get(f'/admin/users/{uid}/modules')['modules'] if m['key'] == f'entity:{books}'][0]
	assert row['takes_mine'] is True and row['people_fields'] == 0
	oid = api.post('/objects/userobjects', {'userentity_id': books})['created_object_id']
	assert sam.get(f'/userfields/userentity-books/{oid}') == {'title': None}
	sam.put(f'/userfields/userentity-books/{oid}', {'title': 'Dune'}, expect=403)


def test_migration_9038_keeps_every_level(tmp_path):
	"""A table from 9006 is rebuilt to take Mine, its rows and delete triggers as they were."""
	from basil_server.config import Config

	config = Config(tmp_path / 'd')
	dbmod.migrate(config)
	db = dbmod.Database(config.db_path)
	with db.transaction():
		db.execute("INSERT INTO users (username, password) VALUES ('kim', 'x')")
		kim = db.scalar("SELECT id FROM users WHERE username = 'kim'")
		db.execute("INSERT INTO basil_module_access (user_id, module, access) VALUES (?, 'stock', 'view'), (?, 'chores', 'mine')", [kim, kim])
		db.execute('DELETE FROM users WHERE id = ?', [kim])
	assert db.scalar('SELECT COUNT(*) FROM basil_module_access') == 0  # the user's rows went with them
	db.close()
