"""Activity (services/activity.py, migration 9035): what's happened, by module, with who and how."""

from urllib.parse import quote

from test_chores import chore
from test_module_access import _set, _user
from test_product_review import _product
from test_school_menus import admin, meals, mealviewer  # noqa: F401 - fixtures


def _texts(api, **params):
	q = '&'.join(f'{k}={v}' for k, v in params.items())
	return [(i['source'], i['text']) for i in api.get('/basil/activity' + (f'?{q}' if q else ''))['items']]


def test_stock_changes_with_who_and_how(api, client, product):
	uid, sam = _user(api, client)
	_set(api, uid, stock='manage')
	sam.post(f'/stock/products/{product["id"]}/add', {'amount': 2})
	used = sam.post(f'/stock/products/{product["id"]}/consume', {'amount': 1, 'spoiled': True})
	sam.post(f"/stock/transactions/{used[0]['transaction_id']}/undo", expect=204)
	got = api.get('/basil/activity?sources=stock')
	added, thrown = [i for i in got['items'] if i['text'] == 'Added Milk'][0], [i for i in got['items'] if i['text'] == 'Threw out Milk'][0]
	assert added['detail'] == '2 Pieces · Fridge' or added['detail'].startswith('2 ')
	# Sam's key was named "test" (test_module_access._user)
	assert (added['user_id'], added['user_name'], added['via'], added['undone']) == (uid, 'Sam', 'test', False)
	assert thrown['undone'] is True and thrown['product_id'] == product['id']
	assert got['waiting'] == 1  # the fixture's Milk, still waiting to be looked over
	assert 'activity' in api.get('/system/info')['server']['features']


def test_each_module_to_those_who_manage_it(api, client, product):
	uid, sam = _user(api, client)
	c = chore(api, 'Bins')
	api.post(f'/chores/{c}/execute', {})
	api.post(f'/stock/products/{product["id"]}/add', {'amount': 1})
	# Edit everywhere: manages nothing, so there's nothing for them
	assert sam.get('/basil/activity', expect=403)['error_message'].startswith("You don't have access")
	_set(api, uid, chores='manage')
	got = sam.get('/basil/activity')
	assert [s['id'] for s in got['sources']] == ['chores']
	assert {i['source'] for i in got['items']} == {'chores'} and ('chores', 'Did Bins') in [(i['source'], i['text']) for i in got['items']]
	assert got['waiting'] is None
	# Asking for a source they can't see shows nothing from it
	assert sam.get('/basil/activity?sources=stock')['items'] == []
	# An admin sees every module, and Admin
	ids = [s['id'] for s in api.get('/basil/activity')['sources']]
	assert ids[:2] == ['products', 'stock'] and 'chores' in ids and ids[-1] == 'admin'


def test_what_each_source_says(api, client, product):
	pid = product['id']
	api.post('/objects/shopping_list', {'product_id': pid, 'amount': 2, 'shopping_list_id': 1})
	rid = api.post('/objects/recipes', {'name': 'Pancakes'})['created_object_id']
	api.put(f'/basil/recipes/{rid}/request', expect=200)
	api.post('/objects/meal_plan', {'day': '2026-12-25', 'type': 'recipe', 'recipe_id': rid})
	c = chore(api, 'Dishes')
	api.post(f'/chores/{c}/execute', {'skipped': True})
	texts = _texts(api)
	for want in [('shopping', 'Put Milk on Shopping list'), ('recipes', 'Added the recipe Pancakes'), ('recipes', 'Asked for Pancakes'),
			('meal_plan', 'Planned Pancakes'), ('chores', 'Skipped Dishes'), ('chores', 'Added the chore Dishes'), ('products', 'Created Milk')]:
		assert want in texts, want
	planned = [i for i in api.get('/basil/activity?sources=meal_plan')['items'] if i['text'] == 'Planned Pancakes'][0]
	assert planned['detail'].startswith('For Fri, Dec 25')
	assert planned['via'] and planned['user_id']
	# Admin: the person and their key
	uid, _ = _user(api, client)
	admin = _texts(api, sources='admin')
	assert ('admin', 'Added Sam') in admin and ('admin', 'Made the API key test') in admin


def test_new_products_say_whether_they_need_a_look_and_parents_dont_show(api, product):
	parent = _product(api, product, 'Cheese', no_own_stock=1)
	got = {i['product_id']: i for i in api.get('/basil/activity?sources=products')['items']}
	assert got[product['id']]['needs_review'] is True and parent not in got
	api.post('/basil/products/recent/reviewed', {'all': True})
	assert api.get('/basil/activity?sources=products')['items'][0]['needs_review'] is False


def test_a_leftover_shows_as_created_but_never_needs_a_look(api, product):
	leftover = _product(api, product, 'Lasagna', leftover=1)
	got = {i['product_id']: i for i in api.get('/basil/activity?sources=products')['items']}
	assert got[leftover]['text'] == 'Created Lasagna' and got[leftover]['needs_review'] is False


def test_pages_run_back_without_gaps(api, product):
	for n in range(5):
		api.post(f'/stock/products/{product["id"]}/add', {'amount': n + 1})
	whole = [i['id'] for i in api.get('/basil/activity')['items']]
	seen, before = [], None
	while True:
		page = api.get('/basil/activity?limit=2' + (f'&before={quote(before)}' if before else ''))
		seen += [i['id'] for i in page['items']]
		before = page['next']
		if not before:
			break
	assert seen == whole and len(set(seen)) == len(seen)


def test_bad_requests(api):
	assert api.get('/basil/activity?before=yesterday', expect=400)['error_message'].startswith('before must be')
	assert api.get('/basil/activity?limit=0', expect=400)['error_message'] == 'limit must be 1 to 200'


def test_a_custom_entitys_items_and_logs_to_its_managers(api, client):
	from test_field_log import _reading
	entity, minutes, book = _reading(api)
	uid, sam = _user(api, client)
	api.post('/basil/field-log', {'field_id': minutes, 'object_id': book, 'user_id': uid})
	key = f'entity:{entity}'
	texts = _texts(api, sources=key)
	assert (key, 'Logged 20 minutes') in texts and (key, 'Added Matilda') in texts
	logged = [i for i in api.get(f'/basil/activity?sources={key}')['items'] if i['text'].startswith('Logged')][0]
	assert logged['detail'] == 'Matilda · For Sam' and logged['object_id'] == str(book)
	# A new entity starts out hidden from Sam; managing it shows it to him, as Reading
	_set(api, uid, **{key: 'manage'})
	assert [s for s in sam.get('/basil/activity')['sources']] == [{'id': key, 'label': 'Reading'}]


def test_filters_by_person_and_device(api, client, product):
	uid, sam = _user(api, client)
	_set(api, uid, stock='manage')
	for n in range(3):
		sam.post(f'/stock/products/{product["id"]}/add', {'amount': n + 1})
		api.post(f'/stock/products/{product["id"]}/add', {'amount': 10})
	got = api.get('/basil/activity?sources=stock')
	assert {'id': uid, 'name': 'Sam'} in got['people']
	assert 'test' in got['devices']  # Sam's key's name (test_module_access._user)
	mine = api.get(f'/basil/activity?sources=stock&user={uid}')['items']
	assert len(mine) == 3 and {i['user_id'] for i in mine} == {uid}
	assert [i['id'] for i in api.get('/basil/activity?sources=stock&via=test')['items']] == [i['id'] for i in mine]
	assert api.get(f'/basil/activity?user={uid}&via=Basil%20Web')['items'] == []
	# A page at a time, with nothing missed or repeated
	seen, before = [], None
	while True:
		page = api.get(f'/basil/activity?sources=stock&user={uid}&limit=1' + (f'&before={quote(before)}' if before else ''))
		seen += [i['id'] for i in page['items']]
		before = page['next']
		if not before:
			break
	assert seen == [i['id'] for i in mine]
	assert api.get('/basil/activity?user=sam', expect=400)['error_message'] == 'user must be a user id, or "none"'
	assert api.get('/basil/activity?since=yesterday', expect=400)['error_message'] == 'since must be a day, YYYY-MM-DD'
	assert 'activity_filters' in api.get('/system/info')['server']['features']


def test_a_filtered_page_reads_on_in_windows(api, client, product, monkeypatch, config):
	from basil_server.services import activity
	monkeypatch.setattr(activity, 'WINDOW', 3)
	monkeypatch.setattr(activity, 'SPARE', 1)
	monkeypatch.setattr(activity, 'SCAN_MAX', 6)
	uid, sam = _user(api, client)
	sam.post(f'/stock/products/{product["id"]}/add', {'amount': 1})
	for _ in range(8):
		api.post(f'/stock/products/{product["id"]}/add', {'amount': 1})
	# A minute apart: entries in the same second come in any order
	from basil_server.db import Database
	db = Database(config.db_path)
	try:
		db.execute("UPDATE stock_log SET row_created_timestamp = datetime('2030-01-01', '+' || id || ' minutes')")
	finally:
		db.close()
	# Sam's is older than what the scan reads at once: a short page, and where to read on from
	first = api.get(f'/basil/activity?sources=stock&user={uid}')
	assert first['items'] == [] and first['next']
	rest = api.get(f'/basil/activity?sources=stock&user={uid}&before={quote(first["next"])}')
	assert [i['user_id'] for i in rest['items']] == [uid] and rest['next'] is None


def test_school_meals_come_from_school_menus(api, admin, meals, mealviewer, config):
	from basil_server.db import Database
	api.post('/objects/meal_plan', {'day': '2030-03-05', 'type': 'note', 'note': 'Tacos', 'section_id': meals['Lunch']})
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}})
	admin.post('/admin/school-menu/sync')
	got = api.get('/basil/activity?sources=meal_plan')
	school = [i for i in got['items'] if i['via'] == 'School menus']
	assert {i['text'] for i in school} == {'Planned Grilled Cheese', 'Planned Chicken Fingers', 'Planned Corn Dogs',
		'Planned Cheese Pizza / Pepperoni Pizza'}
	assert {i['user_id'] for i in school} == {None}
	assert 'School menus' in got['devices']
	assert [i['text'] for i in api.get('/basil/activity?via=School%20menus')['items']] == [i['text'] for i in school]
	# One added before the sync noted where its entries came from still says so
	db = Database(config.db_path)
	try:
		db.execute("DELETE FROM basil_activity_origin WHERE source = 'meal_plan'")
	finally:
		db.close()
	again = api.get('/basil/activity?sources=meal_plan')['items']
	assert {i['text'] for i in again if i['via'] == 'School menus'} == {i['text'] for i in school}
	assert [i['via'] for i in again if i['text'] == 'Planned Tacos'] == [None]


def test_several_people_and_devices_no_one_days_and_words(api, client, product, admin, meals, mealviewer, config):
	from basil_server.db import Database
	uid, sam = _user(api, client)
	_set(api, uid, stock='manage')
	sam.post(f'/stock/products/{product["id"]}/add', {'amount': 1})
	api.post(f'/stock/products/{product["id"]}/consume', {'amount': 1})
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}})
	admin.post('/admin/school-menu/sync')
	texts = lambda q: sorted(i['text'] for i in api.get('/basil/activity?sources=stock,meal_plan&' + q)['items'])
	# Any of a filter's values; "none" is no one
	assert texts(f'user={uid}&user=none') == sorted(['Added Milk', 'Planned Grilled Cheese', 'Planned Chicken Fingers',
		'Planned Corn Dogs', 'Planned Cheese Pizza / Pepperoni Pizza'])
	assert texts(f'user={uid}&via=School%20menus') == []  # every filter set applies
	assert texts('via=test&via=School%20menus&q=pizza') == ['Planned Cheese Pizza / Pepperoni Pizza']
	assert texts('q=milk%20used') == ['Used Milk']
	# Days: Sam's add was yesterday, the rest today
	db = Database(config.db_path)
	try:
		db.execute("UPDATE stock_log SET row_created_timestamp = datetime(row_created_timestamp, '-1 day') WHERE user_id = ?", [uid])
		day = db.scalar("SELECT date(row_created_timestamp) FROM stock_log WHERE user_id = ?", [uid])
		today = db.scalar("SELECT date(row_created_timestamp) FROM stock_log WHERE user_id != ?", [uid])
	finally:
		db.close()
	assert texts(f'until={day}') == ['Added Milk']
	assert 'Added Milk' not in texts(f'since={today}') and 'Used Milk' in texts(f'since={today}')
	assert texts(f'since={day}&until={day}&user={uid}') == ['Added Milk']
	assert 'activity_filters_2' in api.get('/system/info')['server']['features']
