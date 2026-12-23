"""People fields on custom entities (type "user", services/people_field.py): the ids of one or more users."""

from test_labels import printer  # noqa: F401  (the fake label service)
from test_module_access import _user


def _chores(api):
	entity = api.post('/objects/userentities', {'name': 'chores', 'caption': 'Chores'})['created_object_id']
	owner = api.post('/objects/userfields', {'entity': 'userentity-chores', 'name': 'owner', 'caption': 'Owner',
		'type': 'text-single-line'})['created_object_id']
	return entity, owner


def _item(api, entity, owner=None):
	item = api.post('/objects/userobjects', {'userentity_id': entity})['created_object_id']
	if owner is not None:
		api.put(f'/userfields/userentity-chores/{item}', {'owner': owner})
	return item


def test_a_text_field_made_a_people_field_keeps_the_names_it_can(api, client):
	assert 'user_fields' in api.get('/system/info')['server']['features']
	sam, _ = _user(api, client, 'sam')
	ana, _ = _user(api, client, 'ana')
	entity, owner = _chores(api)
	both = _item(api, entity, 'Sam and ana')
	one = _item(api, entity, 'ANA')
	nobody = _item(api, entity, 'Grandma')
	mixed = _item(api, entity, 'Sam, Grandma')

	assert api.get(f'/basil/userfields/{owner}/as-people') == {'kept': 3, 'unmatched': ['Grandma']}
	api.put(f'/objects/userfields/{owner}', {'type': 'user'})
	get = lambda i: api.get(f'/userfields/userentity-chores/{i}')['owner']
	assert get(both) == f'{sam},{ana}'
	assert get(one) == str(ana)
	assert get(nobody) is None
	assert get(mixed) == str(sam)

	# Back to text, it holds their names
	api.put(f'/objects/userfields/{owner}', {'type': 'text-single-line'})
	assert get(both) == 'Sam, Ana'


def test_a_people_field_holds_users_only(api, client):
	sam, _ = _user(api, client, 'sam')
	entity = api.post('/objects/userentities', {'name': 'chores', 'caption': 'Chores'})['created_object_id']
	api.post('/objects/userfields', {'entity': 'userentity-chores', 'name': 'owner', 'caption': 'Owner', 'type': 'user'})
	item = _item(api, entity)
	api.put(f'/userfields/userentity-chores/{item}', {'owner': f'{sam}, 1, {sam}'})
	assert api.get(f'/userfields/userentity-chores/{item}')['owner'] == f'{sam},1'
	api.put(f'/userfields/userentity-chores/{item}', {'owner': '999'}, expect=400)
	api.put(f'/userfields/userentity-chores/{item}', {'owner': 'Sam'}, expect=400)
	api.put(f'/userfields/userentity-chores/{item}', {'owner': [sam]})
	assert api.get(f'/userfields/userentity-chores/{item}')['owner'] == str(sam)

	# A deleted user leaves every people field; no one left is no value
	api.delete(f'/users/{sam}')
	assert api.get(f'/userfields/userentity-chores/{item}')['owner'] is None
	api.put(f'/userfields/userentity-chores/{item}', {'owner': '1'})
	api.put(f'/userfields/userentity-chores/{item}', {'owner': ''})
	assert api.get(f'/userfields/userentity-chores/{item}')['owner'] is None


def test_only_managers_preview_the_change(api, client):
	_, sam = _user(api, client, 'sam')
	_, owner = _chores(api)
	sam.get(f'/basil/userfields/{owner}/as-people', expect=403)
	api.get('/basil/userfields/999/as-people', expect=404)


def test_a_label_prints_names(api, client, printer):  # noqa: F811
	sam, _ = _user(api, client, 'sam')
	entity = api.post('/objects/userentities', {'name': 'chores', 'caption': 'Chores', 'code_prefix': 'C'})['created_object_id']
	api.post('/objects/userfields', {'entity': 'userentity-chores', 'name': 'task', 'caption': 'Task', 'type': 'text-single-line', 'on_label': 1, 'sort_number': 1})
	api.post('/objects/userfields', {'entity': 'userentity-chores', 'name': 'owner', 'caption': 'Owner', 'type': 'user', 'on_label': 1, 'sort_number': 2})
	item = _item(api, entity)
	api.put(f'/userfields/userentity-chores/{item}', {'task': 'Dishes', 'owner': f'1,{sam}'})
	sent = api.get(f'/basil/items/{item}/printlabel')
	assert sent['product'] == 'Dishes' and sent['lines'][0].endswith(', Sam')
