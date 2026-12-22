"""Log fields on custom entities (migration 9024, services/field_log.py): a number whose value is the total of
its entries, each with who, when and how much."""

from test_module_access import _set, _user


def _reading(api):
	"""A Reading list with a Minutes log (20 a tap) and a plain Title, and one book."""
	entity = api.post('/objects/userentities', {'name': 'reading', 'caption': 'Reading'})['created_object_id']
	minutes = api.post('/objects/userfields', {'entity': 'userentity-reading', 'name': 'minutes', 'caption': 'Minutes',
		'type': 'number-integral', 'log': {'unit': 'minutes', 'step': 20}})['created_object_id']
	api.post('/objects/userfields', {'entity': 'userentity-reading', 'name': 'title', 'caption': 'Title', 'type': 'text-single-line'})
	book = api.post('/objects/userobjects', {'userentity_id': entity})['created_object_id']
	api.put(f'/userfields/userentity-reading/{book}', {'title': 'Matilda'})
	return entity, minutes, book


def test_logging_adds_up_with_who_and_when(api, client):
	assert 'field_log' in api.get('/system/info')['server']['features']
	entity, minutes, book = _reading(api)
	assert api.get(f'/objects/userfields/{minutes}')['log'] == '{"unit": "minutes", "step": 20}'
	sam, _ = _user(api, client)

	first = api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': sam})
	assert first['total'] == 20 and first['entry']['amount'] == 20 and first['entry']['user_id'] == sam
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'amount': 35, 'at': '2020-01-02', 'note': 'Chapter 3'})
	assert api.get(f'/userfields/userentity-reading/{book}')['minutes'] == '55'  # grocy sees the total

	log = api.get(f'/basil/field-log/{entity}')
	assert log['fields'] == [{'id': minutes, 'name': 'minutes', 'caption': 'Minutes', 'unit': 'minutes', 'step': 20}]
	assert {p['id']: p['name'] for p in log['people']}[sam] == 'Sam'
	assert log['me'] == 1
	assert [e['amount'] for e in log['entries']] == [20, 35]  # newest first
	older = log['entries'][1]
	assert older['user_id'] == 1 and older['at'] == '2020-01-02 12:00:00' and older['note'] == 'Chapter 3'  # the caller's
	assert [e['amount'] for e in api.get(f'/basil/field-log/{entity}?since=2020-01-03')['entries']] == [20]

	assert api.delete(f'/basil/field-log/{first["entry"]["id"]}', expect=200) == {'object_id': str(book), 'total': 35}
	assert api.get(f'/userfields/userentity-reading/{book}')['minutes'] == '35'

	# Whole numbers only on a whole number field; a person must be a user; the item must be the field's entity's
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'amount': 1.5}, expect=400)
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': 999}, expect=400)
	other = api.post('/objects/userentities', {'name': 'tools', 'caption': 'Tools'})['created_object_id']
	saw = api.post('/objects/userobjects', {'userentity_id': other})['created_object_id']
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': saw}, expect=404)

	# Deleting the item forgets its entries
	api.delete(f'/objects/userobjects/{book}')
	assert api.get(f'/basil/field-log/{entity}')['entries'] == []


def test_a_number_made_a_log_keeps_its_value(api):
	entity = api.post('/objects/userentities', {'name': 'tools', 'caption': 'Tools'})['created_object_id']
	uses = api.post('/objects/userfields', {'entity': 'userentity-tools', 'name': 'uses', 'caption': 'Uses',
		'type': 'number-integral'})['created_object_id']
	saw = api.post('/objects/userobjects', {'userentity_id': entity})['created_object_id']
	api.put(f'/userfields/userentity-tools/{saw}', {'uses': '7'})
	api.put(f'/objects/userfields/{uses}', {'log': '{"unit": "uses", "step": 1}'})
	entries = api.get(f'/basil/field-log/{entity}')['entries']
	assert [(e['amount'], e['user_id'], e['note']) for e in entries] == [(7, None, 'Before the log')]
	assert api.post('/basil/field-log', {'field_id': uses, 'object_id': saw})['total'] == 8

	# Only numbers can be logs, and a step is above 0
	api.post('/objects/userfields', {'entity': 'userentity-tools', 'name': 'brand', 'caption': 'Brand',
		'type': 'text-single-line', 'log': {'unit': 'x'}}, expect=400)
	api.put(f'/objects/userfields/{uses}', {'log': {'step': 0}}, expect=400)
	# Made a plain number again, it can't be logged
	api.put(f'/objects/userfields/{uses}', {'log': None})
	api.post('/basil/field-log', {'field_id': uses, 'object_id': saw}, expect=404)


def test_viewers_read_and_editors_log(api, client):
	uid, sam = _user(api, client)
	entity, minutes, book = _reading(api)
	sam.get(f'/basil/field-log/{entity}', expect=403)  # a new list is hidden from others
	_set(api, uid, **{f'entity:{entity}': 'view'})
	assert sam.get(f'/basil/field-log/{entity}')['entries'] == []
	sam.post('/basil/field-log', {'field_id': minutes, 'object_id': book}, expect=403)
	_set(api, uid, **{f'entity:{entity}': 'edit'})
	added = sam.post('/basil/field-log', {'field_id': minutes, 'object_id': book})
	assert added['entry']['user_id'] == uid and added['total'] == 20
	sam.delete(f'/basil/field-log/{added["entry"]["id"]}', expect=200)


def test_only_managers_log_for_someone_else(api, client):
	"""Without manage on the list, you log for yourself and delete only your own entries."""
	uid, sam = _user(api, client)
	entity, minutes, book = _reading(api)
	_set(api, uid, **{f'entity:{entity}': 'edit'})
	assert sam.get(f'/basil/field-log/{entity}')['manage'] is False
	assert api.get(f'/basil/field-log/{entity}')['manage'] is True  # the admin
	sam.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': 1}, expect=403)
	sam.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': None}, expect=403)
	mine = sam.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': uid})['entry']
	theirs = api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': uid, 'amount': 5})['entry']
	admins = api.post('/basil/field-log', {'field_id': minutes, 'object_id': book})['entry']
	sam.delete(f'/basil/field-log/{admins["id"]}', expect=403)
	sam.delete(f'/basil/field-log/{theirs["id"]}', expect=200)  # logged for Sam by the admin: still Sam's
	sam.delete(f'/basil/field-log/{mine["id"]}', expect=200)

	_set(api, uid, **{f'entity:{entity}': 'manage'})
	assert sam.get(f'/basil/field-log/{entity}')['manage'] is True
	sam.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': 1})
	sam.delete(f'/basil/field-log/{admins["id"]}', expect=200)
