"""Item codes and labels for custom entities, library style (migration 9015, services/item_codes.py)."""

from test_labels import printer  # noqa: F401  (the fake label service)
from test_module_access import _set, _user


def _books(api, prefix='bk-'):
	"""A Books entity numbered with prefix, with Title and Author on the label and a scannable ISBN."""
	entity = api.post('/objects/userentities', {'name': 'books', 'caption': 'Books', 'code_prefix': prefix})['created_object_id']
	for i, (name, caption, extra) in enumerate((
			('title', 'Title', {'on_label': True}),
			('author', 'Author', {'on_label': 1}),
			('isbn', 'ISBN', {'scan_barcode': 1}),
			('cover', 'Cover', {'on_label': 1, 'type': 'image'})), start=1):
		api.post('/objects/userfields', {'entity': 'userentity-books', 'name': name, 'caption': caption,
			'type': 'text-single-line', 'sort_number': i, **extra})
	return entity


def _book(api, entity, title, author=None):
	oid = api.post('/objects/userobjects', {'userentity_id': entity})['created_object_id']
	api.put(f'/userfields/userentity-books/{oid}', {'title': title, **({'author': author} if author else {})})
	return oid


def _code(api, oid):
	return api.get(f'/objects/userobjects/{oid}')['basil_code']


def test_numbered_codes_and_finding_an_item(api):
	assert 'item_labels' in api.get('/system/info')['server']['features']
	books = _books(api)
	entity = api.get(f'/objects/userentities/{books}')
	assert entity['code_prefix'] == 'BK' and entity['code_next'] == 1  # capitals, no dash
	fields = {f['name']: f for f in api.get('/objects/userfields') if f['entity'] == 'userentity-books'}
	assert fields['title']['on_label'] == 1 and fields['isbn']['on_label'] == 0

	dune = _book(api, books, 'Dune', 'Frank Herbert')
	emma = _book(api, books, 'Emma')
	assert _code(api, dune) == 'BK-0001' and _code(api, emma) == 'BK-0002'
	listed = {o['id']: o['basil_code'] for o in api.get('/objects/userobjects')}
	assert listed == {dune: 'BK-0001', emma: 'BK-0002'}

	found = api.get('/basil/items/by-code/bk-0001')  # any case
	assert found['entity'] == {'id': books, 'name': 'books', 'caption': 'Books'}
	assert found['object']['id'] == dune and found['object']['userfields']['title'] == 'Dune'
	assert found['object']['basil_code'] == 'BK-0001'
	assert api.get('/basil/items/by-code/BK-9999', expect=404)['error_message'] == 'No item has the code BK-9999'

	# An entity without a prefix leaves its items without codes
	tools = api.post('/objects/userentities', {'name': 'tools', 'caption': 'Tools'})['created_object_id']
	saw = api.post('/objects/userobjects', {'userentity_id': tools})['created_object_id']
	assert _code(api, saw) is None
	assert 'no code prefix' in api.put(f'/basil/items/{saw}/code', {}, expect=400)['error_message']


def test_prefix_and_next_number_are_checked(api):
	api.post('/objects/userentities', {'name': 'x', 'caption': 'X', 'code_prefix': 'TOO-LONG-PREFIX'}, expect=400)
	api.post('/objects/userentities', {'name': 'x', 'caption': 'X', 'code_prefix': 'a b'}, expect=400)
	books = _books(api)
	api.put(f'/objects/userentities/{books}', {'code_next': 0}, expect=400)
	api.put(f'/objects/userentities/{books}', {'code_next': 40})
	assert _code(api, _book(api, books, 'Later')) == 'BK-0040'
	# Once a label is issued, the prefix stays: not changed, not cleared (the next number still can)
	assert "prefix can't change" in api.put(f'/objects/userentities/{books}', {'code_prefix': 'LB'}, expect=400)['error_message']
	api.put(f'/objects/userentities/{books}', {'code_prefix': ''}, expect=400)
	api.put(f'/objects/userentities/{books}', {'code_prefix': 'bk-', 'code_next': 50})  # the same, as typed
	assert api.get(f'/objects/userentities/{books}')['code_prefix'] == 'BK'
	# Before any is issued it can change, and an empty prefix turns numbering off
	films = api.post('/objects/userentities', {'name': 'films', 'caption': 'Films', 'code_prefix': 'FM'})['created_object_id']
	api.put(f'/objects/userentities/{films}', {'code_prefix': 'DVD'})
	api.put(f'/objects/userentities/{films}', {'code_prefix': ''})
	assert api.get(f'/objects/userentities/{films}')['code_prefix'] is None
	assert _code(api, api.post('/objects/userobjects', {'userentity_id': films})['created_object_id']) is None


def test_stickers_and_taken_codes(api, product):
	books = _books(api)
	dune = _book(api, books, 'Dune')
	emma = _book(api, books, 'Emma')
	# A pre-printed sticker replaces the number
	assert api.put(f'/basil/items/{dune}/code', {'code': ' LIB-77 '}, expect=200) == {'code': 'LIB-77'}
	assert api.get('/basil/items/by-code/lib-77')['object']['id'] == dune
	assert api.get('/basil/items/by-code/BK-0001', expect=404)
	# ...but not one another item, or a product, already has
	assert api.put(f'/basil/items/{emma}/code', {'code': 'lib-77'}, expect=409)['error_message'] == \
		'lib-77 is already an item in Books'
	api.post('/objects/product_barcodes', {'product_id': product['id'], 'barcode': '5901234123457'})
	assert api.put(f'/basil/items/{emma}/code', {'code': '5901234123457'}, expect=409)['error_message'] == \
		"5901234123457 is already a product's barcode"
	api.put(f'/basil/items/{emma}/code', {'code': 'grcy:p:1'}, expect=400)
	api.put(f'/basil/items/{emma}/code', {'code': 'two words'}, expect=400)
	# The numbering skips a number a sticker took
	api.put(f'/basil/items/{dune}/code', {'code': 'BK-0003'}, expect=200)
	third = _book(api, books, 'Third')
	assert _code(api, third) == 'BK-0004'
	# null takes a code away; {} numbers it again
	assert api.put(f'/basil/items/{emma}/code', {'code': None}, expect=200) == {'code': None}
	assert _code(api, emma) is None
	assert api.put(f'/basil/items/{emma}/code', {}, expect=200) == {'code': 'BK-0005'}


def test_printing_a_label(api, printer):  # noqa: F811
	books = _books(api)
	dune = _book(api, books, 'Dune', 'Frank Herbert')
	sent = api.get(f'/basil/items/{dune}/printlabel')
	assert sent['product'] == 'Dune' and sent['lines'] == ['Frank Herbert']  # the image field isn't printed
	assert sent['grocycode'] == 'BK-0001' and sent['code_text'] == 'BK-0001' and sent['entity'] == 'Books'
	body = printer[-1]['body']
	assert body['product'] == 'Dune' and body['code_text'] == 'BK-0001' and body['lines'] == ['Frank Herbert']

	# An item without a code is numbered as it prints; one with no ticked value falls back to the entity
	api.put(f'/basil/items/{dune}/code', {'code': None}, expect=200)
	assert api.get(f'/basil/items/{dune}/printlabel')['grocycode'] == 'BK-0002'
	blank = api.post('/objects/userobjects', {'userentity_id': books})['created_object_id']
	assert api.get(f'/basil/items/{blank}/printlabel')['product'] == 'Books'

	# With nothing ticked, the first single-line text field is the name
	tools = api.post('/objects/userentities', {'name': 'tools', 'caption': 'Tools', 'code_prefix': 'T'})['created_object_id']
	api.post('/objects/userfields', {'entity': 'userentity-tools', 'name': 'size', 'caption': 'Size', 'type': 'number', 'sort_number': 1})
	api.post('/objects/userfields', {'entity': 'userentity-tools', 'name': 'label', 'caption': 'Label', 'type': 'text-single-line', 'sort_number': 2})
	saw = api.post('/objects/userobjects', {'userentity_id': tools})['created_object_id']
	api.put(f'/userfields/userentity-tools/{saw}', {'size': '12', 'label': 'Hand saw'})
	sent = api.get(f'/basil/items/{saw}/printlabel')
	assert sent['product'] == 'Hand saw' and sent['lines'] == [] and sent['grocycode'] == 'T-0001'


def test_access_and_deleting(api, client):
	books = _books(api)
	dune = _book(api, books, 'Dune')
	uid, sam = _user(api, client)
	_set(api, uid, **{f'entity:{books}': 'none'})
	sam.get('/basil/items/by-code/BK-0001', expect=403)
	_set(api, uid, **{f'entity:{books}': 'view'})
	assert sam.get('/basil/items/by-code/BK-0001')['object']['id'] == dune
	sam.put(f'/basil/items/{dune}/code', {'code': 'MINE'}, expect=403)
	_set(api, uid, **{f'entity:{books}': 'edit'})
	sam.put(f'/basil/items/{dune}/code', {'code': 'MINE'}, expect=200)

	api.delete(f'/objects/userobjects/{dune}')
	api.get('/basil/items/by-code/MINE', expect=404)
	emma = _book(api, books, 'Emma')
	code = _code(api, emma)
	api.delete(f'/objects/userentities/{books}')
	api.get(f'/basil/items/by-code/{code}', expect=404)


def test_migration_9016_numbers_items_added_before_the_prefix(api, client, config):
	"""An existing install: items added while the list had no prefix get codes, in the order they were added."""
	from basil_server.db import Database, migrate
	books = _books(api, prefix='')
	old = [_book(api, books, t) for t in ('Dune', 'Emma', 'Ulysses', 'Beloved')]
	assert all(_code(api, oid) is None for oid in old)
	api.put(f'/basil/items/{old[2]}/code', {'code': '9780141182803'}, expect=200)  # a sticker stays
	api.put(f'/objects/userentities/{books}', {'code_prefix': 'BK', 'code_next': 1})
	newer = _book(api, books, 'Middlemarch')  # numbered as it's added
	assert _code(api, newer) == 'BK-0001'
	# A list with no prefix is left alone
	tools = api.post('/objects/userentities', {'name': 'tools', 'caption': 'Tools'})['created_object_id']
	saw = api.post('/objects/userobjects', {'userentity_id': tools})['created_object_id']

	db = Database(config.db_path)
	try:
		db.execute('DELETE FROM migrations WHERE migration = 9016')
	finally:
		db.close()
	assert migrate(config) == 1

	assert [_code(api, oid) for oid in old] == ['BK-0002', 'BK-0003', '9780141182803', 'BK-0004']
	assert _code(api, newer) == 'BK-0001' and _code(api, saw) is None
	assert api.get(f'/objects/userentities/{books}')['code_next'] == 5


def test_codes_on_cards_is_kept_per_entity(api):
	"""Whether a list's cards show its items' codes (migration 9018): on unless turned off."""
	assert 'codes_on_cards' in api.get('/system/info')['server']['features']
	books = _books(api)
	assert api.get(f'/objects/userentities/{books}')['codes_on_cards'] == 1
	api.put(f'/objects/userentities/{books}', {'codes_on_cards': False})
	assert api.get(f'/objects/userentities/{books}')['codes_on_cards'] == 0
	api.put(f'/objects/userentities/{books}', {'codes_on_cards': '1'})
	assert api.get(f'/objects/userentities/{books}')['codes_on_cards'] == 1
	films = api.post('/objects/userentities', {'name': 'films', 'caption': 'Films', 'codes_on_cards': 0})['created_object_id']
	assert api.get(f'/objects/userentities/{films}')['codes_on_cards'] == 0
	# Hidden from the cards, the code still finds the item
	api.put(f'/objects/userentities/{books}', {'codes_on_cards': 0})
	dune = _book(api, books, 'Dune')
	assert api.get('/basil/items/by-code/BK-0001')['object']['id'] == dune
	api.put(f'/objects/userentities/{books}', {'codes_on_cards': 'maybe'}, expect=400)


def test_a_list_can_turn_label_printing_off(api, printer):  # noqa: F811
	books = _books(api)
	dune = _book(api, books, 'Dune')
	assert 'label_switch' in api.get('/system/info')['server']['features']
	assert api.get(f'/objects/userentities/{books}')['print_labels'] == 1
	api.put(f'/objects/userentities/{books}', {'print_labels': False})
	assert api.get(f'/objects/userentities/{books}')['print_labels'] == 0
	api.get(f'/basil/items/{dune}/printlabel', expect=400)
	api.put(f'/objects/userentities/{books}', {'print_labels': True})
	assert api.get(f'/basil/items/{dune}/printlabel')['product'] == 'Dune'
