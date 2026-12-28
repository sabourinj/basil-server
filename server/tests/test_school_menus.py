"""The school menu from MealViewer (the other services are in test_menu_sources.py), into the meal plan (migration 9020, services/school_menus.py). MealViewer
is faked with answers shaped like its real ones."""

import datetime as dt

import pytest

from basil_server.errors import GrocyError
from basil_server.services import school_menus
from test_web import session_api

TODAY = dt.date(2030, 3, 4)  # a Monday


def item(name, kind):
	return {'item_Name': name, 'item_Type': kind}


def answer(days: dict, name='Example Elementary') -> dict:
	"""MealViewer's answer: days are {"YYYY-MM-DD": {"Lunch": [items], "Breakfast": [items]}}."""
	return {
		'physicalLocation': {'name': name, 'physicalLocationLookup': 'ExampleElementary'},
		'menuSchedules': [{
			'dateInformation': {'dateFull': day + 'T00:00:00'},
			'menuBlocks': [{'blockName': block, 'cafeteriaLineList': {'data': [{'name': '', 'foodItemList': {'data': items}}]}}
				for block, items in blocks.items()],
		} for day, blocks in days.items()],
	}


BREAKFAST = [item('Muffins', 'BREAKFAST'), item('Toast', 'BREAKFAST'), item('Yogurt Cup', 'Community'),
	item('Banana', 'VEGETABLES')]
WEEK = {
	'2030-03-04': {'Breakfast': BREAKFAST, 'Lunch': [item('Grilled Cheese', 'ENTREES'), item('Tomato Soup', 'VEGETABLES')]},
	'2030-03-05': {'Breakfast': BREAKFAST, 'Lunch': [item('Chicken Fingers', 'ENTREES'), item('Carrot Sticks', 'VEGETABLES')]},
	'2030-03-06': {'Breakfast': BREAKFAST, 'Lunch': [item('Corn Dogs', 'Community'), item('Green Beans', 'VEGETABLES')]},
	'2030-03-07': {'Breakfast': [item('Early Release', 'MISCELLANEOUS'), item('No Breakfast/Lunch', 'MISCELLANEOUS')],
		'Lunch': [item('Early Release', 'MISCELLANEOUS'), item('No Breakfast/Lunch', 'MISCELLANEOUS')]},
	'2030-03-08': {'Breakfast': BREAKFAST, 'Lunch': [item('Cheese Pizza', 'ENTREES'), item('Pepperoni Pizza', 'ENTREES'),
		item('Side Salad', 'VEGETABLES'), item('Milk', 'MILK')]},
	'2030-03-11': {'Breakfast': [item('Winter Break', 'MISCELLANEOUS')], 'Lunch': [item('Winter Break', 'MISCELLANEOUS')]},
}


class FakeMealViewer:
	def __init__(self, days):
		self.days = days
		self.asked = []
		self.error = None

	def __call__(self, school, start, end):
		self.asked.append((school, start, end))
		if self.error:
			raise self.error
		return answer({d: b for d, b in self.days.items() if start.isoformat() <= d <= end.isoformat()})


@pytest.fixture
def mealviewer(monkeypatch):
	fake = FakeMealViewer(dict(WEEK))
	monkeypatch.setattr(school_menus, 'fetch', fake)
	monkeypatch.setattr(school_menus, '_today', lambda: TODAY)
	return fake


@pytest.fixture
def admin(client):
	return session_api(client)


@pytest.fixture
def meals(api):
	return {name: api.post('/objects/meal_plan_sections', {'name': name})['created_object_id']
		for name in ('Breakfast', 'Lunch', 'Kids Lunch')}


def plan(api, section):
	return {m['day'][:10]: m['note'] for m in api.get('/objects/meal_plan') if m['section_id'] == section}


def test_mains_only_and_no_days_off():
	def note(items, show=None):
		return school_menus.main_dishes([(i['item_Name'], i['item_Type'].upper()) for i in items], show)
	assert note(WEEK['2030-03-05']['Lunch']) == 'Chicken Fingers'
	# A main the district types "Community" still counts; two entrées are two choices
	assert note(WEEK['2030-03-06']['Lunch']) == 'Corn Dogs'
	assert note(WEEK['2030-03-08']['Lunch']) == 'Cheese Pizza / Pepperoni Pizza'
	assert note(WEEK['2030-03-07']['Lunch']) is None
	assert note(WEEK['2030-03-11']['Lunch']) is None
	# Only sides: the first; more than three mains: the rest counted
	assert note([item('Garden Salad', 'VEGETABLES'), item('Apple', 'FRUIT')]) == 'Garden Salad'
	assert note([item(n, 'ENTREES') for n in 'ABCDE']) == 'A / B / C + 2 more'
	# Chosen types instead of the guess
	assert note(WEEK['2030-03-08']['Lunch'], ['VEGETABLES']) == 'Side Salad'


def test_school_names_and_addresses():
	assert school_menus.school_from('https://schools.mealviewer.com/school/ExampleElementary/') == 'ExampleElementary'
	assert school_menus.school_from(' ExampleElementary ') == 'ExampleElementary'
	with pytest.raises(GrocyError):
		school_menus.school_from('Example Elementary School')


def test_a_school_week_goes_in_kids_lunch(api, admin, meals, mealviewer):
	assert admin.get('/admin/school-menu')['settings'] is None
	admin.put('/admin/school-menu', {'school': 'https://schools.mealviewer.com/school/ExampleElementary',
		'meals': {'Lunch': meals['Kids Lunch'], 'Breakfast': None}})
	got = admin.get('/admin/school-menu')
	assert got['settings'] == {'service': 'mealviewer', 'school': 'ExampleElementary', 'building': None,
		'meals': {'Lunch': meals['Kids Lunch']}, 'show_types': None, 'source': None, 'users': [], 'users_off': []}
	assert {m['name'] for m in got['meals']} >= {'Breakfast', 'Lunch', 'Kids Lunch'}

	r = admin.post('/admin/school-menu/sync')
	assert r == {'service': 'mealviewer', 'school': 'ExampleElementary', 'school_name': 'Example Elementary', 'added': 4, 'updated': 0,
		'removed': 0, 'school_days': 4}
	assert mealviewer.asked[-1] == ('ExampleElementary', TODAY, TODAY + dt.timedelta(days=13))
	assert plan(api, meals['Kids Lunch']) == {
		'2030-03-04': 'Grilled Cheese', '2030-03-05': 'Chicken Fingers', '2030-03-06': 'Corn Dogs',
		'2030-03-08': 'Cheese Pizza / Pepperoni Pizza'}
	assert plan(api, meals['Breakfast']) == {}
	status = admin.get('/admin/school-menu')['status']
	assert status['ok'] and status['added'] == 4

	# Again: nothing changes
	assert admin.post('/admin/school-menu/sync')['added'] == 0
	assert len(plan(api, meals['Kids Lunch'])) == 4


def test_menu_changes_and_peoples_changes(api, admin, meals, mealviewer):
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}})
	# A lunch packed from home on Tuesday stays, and the school's isn't added beside it
	api.post('/objects/meal_plan', {'day': '2030-03-05', 'type': 'note', 'note': 'Packed lunch', 'section_id': meals['Kids Lunch']})
	admin.post('/admin/school-menu/sync')
	lunches = plan(api, meals['Kids Lunch'])
	assert lunches['2030-03-05'] == 'Packed lunch'

	entries = {m['day'][:10]: m for m in api.get('/objects/meal_plan') if m['section_id'] == meals['Kids Lunch']}
	# A person edits Monday's and deletes Wednesday's
	api.put(f"/objects/meal_plan/{entries['2030-03-04']['id']}", {'note': 'Grilled cheese, no soup'})
	api.delete(f"/objects/meal_plan/{entries['2030-03-06']['id']}")
	# The school changes Friday's lunch, and makes Monday and Wednesday days off
	mealviewer.days['2030-03-08'] = {'Lunch': [item('Pasta', 'ENTREES'), item('Breadstick', 'GRAINS')]}
	mealviewer.days['2030-03-04'] = mealviewer.days['2030-03-06'] = {'Lunch': [item('Snow Day', 'MISCELLANEOUS')]}
	r = admin.post('/admin/school-menu/sync')
	assert (r['added'], r['updated'], r['removed']) == (0, 1, 0)
	lunches = plan(api, meals['Kids Lunch'])
	assert lunches['2030-03-04'] == 'Grilled cheese, no soup'  # theirs now
	assert '2030-03-06' not in lunches  # deleted stays deleted
	assert lunches['2030-03-08'] == 'Pasta / Breadstick'  # GRAINS isn't a side Basil knows

	# Wednesday comes back as a school day: still not added back
	mealviewer.days['2030-03-06'] = WEEK['2030-03-06']
	admin.post('/admin/school-menu/sync')
	assert '2030-03-06' not in plan(api, meals['Kids Lunch'])

	# Friday becomes a day off: the school's own note goes
	mealviewer.days['2030-03-08'] = {'Lunch': [item('Winter Break', 'MISCELLANEOUS')]}
	assert admin.post('/admin/school-menu/sync')['removed'] == 1
	assert '2030-03-08' not in plan(api, meals['Kids Lunch'])


def test_choosing_the_types_to_show(api, admin, meals, mealviewer):
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}})
	r = admin.get('/admin/school-menu/types')
	kinds = {t['type']: t for t in r['types']}
	# Only the lunches' types, as Breakfast isn't added; days off's MISCELLANEOUS isn't a type
	assert set(kinds) == {'ENTREES', 'VEGETABLES', 'COMMUNITY', 'MILK'}
	assert kinds['ENTREES']['examples'] == ['Grilled Cheese', 'Chicken Fingers', 'Cheese Pizza']
	assert kinds['VEGETABLES']['side'] and not kinds['VEGETABLES']['shown']
	assert kinds['COMMUNITY']['shown'] and not kinds['COMMUNITY']['side']
	assert r['types'][0]['type'] == 'ENTREES'  # most used first

	# Another school, before it's saved: all its blocks
	other = admin.get('/admin/school-menu/types?school=OtherSchool')
	assert other['school'] == 'OtherSchool' and 'BREAKFAST' in {t['type'] for t in other['types']}

	admin.post('/admin/school-menu/sync')
	# Entrées only: Wednesday's Community corn dogs give way to its first item
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}, 'show_types': ['entrees']})
	assert admin.get('/admin/school-menu')['settings']['show_types'] == ['ENTREES']
	assert {t['type']: t['shown'] for t in admin.get('/admin/school-menu/types')['types']}['COMMUNITY'] is False
	assert admin.post('/admin/school-menu/sync')['updated'] == 0  # the corn dogs are its first item anyway
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']},
		'show_types': ['ENTREES', 'VEGETABLES']})
	admin.post('/admin/school-menu/sync')
	assert plan(api, meals['Kids Lunch'])['2030-03-05'] == 'Chicken Fingers / Carrot Sticks'


def test_settings_are_checked_and_cleared(admin, meals, mealviewer):
	admin.put('/admin/school-menu', {'school': 'Example Elementary School', 'meals': {'Lunch': meals['Kids Lunch']}}, expect=400)
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': 9999}}, expect=400)
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {}}, expect=400)
	admin.post('/admin/school-menu/sync', expect=400)  # no school yet
	admin.get('/admin/school-menu/types', expect=400)

	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}})
	mealviewer.error = GrocyError("Couldn't reach MealViewer: down", 502)
	admin.post('/admin/school-menu/sync', expect=502)
	status = admin.get('/admin/school-menu')['status']
	assert status['ok'] is False and 'down' in status['message']

	admin.put('/admin/school-menu', {'school': ''})
	got = admin.get('/admin/school-menu')
	assert (got['settings'], got['status']) == (None, None)


def test_only_an_admin_sets_the_school_menu(client, api):
	api.post('/users', {'username': 'kid', 'password': 'kidkidkid'}, expect=204)
	user_id = next(u['id'] for u in api.get('/users') if u['username'] == 'kid')
	api.put(f'/users/{user_id}/permissions', {'permissions': []})
	kid = session_api(client, 'kid', 'kidkidkid')
	kid.get('/admin/school-menu', expect=403)
	kid.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': 1}}, expect=403)
	kid.post('/admin/school-menu/sync', expect=403)
	kid.get('/admin/school-menu/types', expect=403)


def test_school_meals_are_marked_fixed_and_hidden_per_day(api, admin, meals, mealviewer):
	admin.put('/admin/school-menu', {'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}})
	api.post('/objects/meal_plan', {'day': '2030-03-05', 'type': 'note', 'note': 'Leftovers', 'section_id': meals['Lunch']})
	admin.post('/admin/school-menu/sync')
	assert 'school_meals' in api.get('/system/info')['server']['features']
	rows = {(m['day'][:10], m['section_id']): m for m in api.get('/objects/meal_plan')}
	monday = rows[('2030-03-04', meals['Kids Lunch'])]
	assert monday['basil_school'] is True
	assert rows[('2030-03-05', meals['Lunch'])]['basil_school'] is False
	assert api.get(f"/objects/meal_plan/{monday['id']}")['basil_school'] is True

	# It stays on the school's day and in its meal; the same day and meal is fine
	for change in ({'day': '2030-03-05'}, {'section_id': meals['Lunch']}):
		r = api.put(f"/objects/meal_plan/{monday['id']}", change, expect=409)
		assert 'hide it' in r['error_message']
	api.put(f"/objects/meal_plan/{monday['id']}", {'day': '2030-03-04', 'section_id': meals['Kids Lunch'], 'basil_school': True})

	# Hidden for Monday: gone from the plan, listed, and not added back
	assert api.get('/basil/school-meals/hidden') == {'meals': []}
	api.delete(f"/objects/meal_plan/{monday['id']}")
	hidden = [{'day': '2030-03-04', 'section_id': meals['Kids Lunch'], 'note': 'Grilled Cheese'}]
	assert api.get('/basil/school-meals/hidden') == {'meals': hidden}
	assert api.get('/basil/school-meals/hidden?from=2030-03-05') == {'meals': []}
	admin.post('/admin/school-menu/sync')
	assert '2030-03-04' not in plan(api, meals['Kids Lunch'])

	# The menu changes while it's hidden: shown again, it's what the school serves now
	mealviewer.days['2030-03-04'] = {'Lunch': [item('Tacos', 'ENTREES')]}
	admin.post('/admin/school-menu/sync')
	assert api.get('/basil/school-meals/hidden')['meals'][0]['note'] == 'Tacos'
	new_id = api.post('/basil/school-meals/show', {'day': '2030-03-04', 'section_id': meals['Kids Lunch']})['created_object_id']
	assert api.get(f'/objects/meal_plan/{new_id}')['basil_school'] is True
	assert plan(api, meals['Kids Lunch'])['2030-03-04'] == 'Tacos'
	assert api.get('/basil/school-meals/hidden') == {'meals': []}
	api.post('/basil/school-meals/show', {'day': '2030-03-04', 'section_id': meals['Kids Lunch']}, expect=404)
	api.post('/basil/school-meals/show', {'day': 'Monday', 'section_id': meals['Kids Lunch']}, expect=400)

	# A hidden day that becomes a day off isn't offered
	api.delete(f'/objects/meal_plan/{new_id}')
	mealviewer.days['2030-03-04'] = {'Lunch': [item('Snow Day', 'MISCELLANEOUS')]}
	admin.post('/admin/school-menu/sync')
	assert api.get('/basil/school-meals/hidden') == {'meals': []}


def test_school_meals_are_done_once_eaten(api, admin, meals, mealviewer, monkeypatch):
	api.put(f"/objects/meal_plan_sections/{meals['Kids Lunch']}", {'time_info': '12:00'})
	admin.put('/admin/school-menu', {'school': 'ExampleElementary',
		'meals': {'Lunch': meals['Kids Lunch'], 'Breakfast': meals['Breakfast']}})
	admin.post('/admin/school-menu/sync')
	monkeypatch.setattr(school_menus, '_now', lambda: dt.datetime(2030, 3, 5, 12, 30))
	api.post('/objects/meal_plan', {'day': '2030-03-04', 'type': 'note', 'note': 'Leftovers', 'section_id': meals['Lunch']})
	done = {(m['day'][:10], m['section_id']): int(m['done'] or 0) for m in api.get('/objects/meal_plan')}
	# Lunch has a time: done once it's passed, today too
	assert done[('2030-03-04', meals['Kids Lunch'])] == 1
	assert done[('2030-03-05', meals['Kids Lunch'])] == 1
	assert done[('2030-03-06', meals['Kids Lunch'])] == 0
	# Breakfast has none: done once its day is over
	assert done[('2030-03-04', meals['Breakfast'])] == 1
	assert done[('2030-03-05', meals['Breakfast'])] == 0
	# Only school meals
	assert done[('2030-03-04', meals['Lunch'])] == 0
	# Kept, not just shown that way
	monkeypatch.setattr(school_menus, '_now', lambda: dt.datetime(2030, 3, 1))
	again = {(m['day'][:10], m['section_id']): int(m['done'] or 0) for m in api.get('/objects/meal_plan')}
	assert again[('2030-03-04', meals['Kids Lunch'])] == 1


def test_several_schools_each_with_their_kids(api, admin, meals, mealviewer, monkeypatch):
	for name in ('Sam', 'Alex'):
		api.post('/users', {'username': name.lower(), 'first_name': name, 'password': 'pw'}, expect=204)
	ids = {u['first_name']: u['id'] for u in api.get('/users')}
	sam, alex = ids['Sam'], ids['Alex']
	teen = api.post('/objects/meal_plan_sections', {'name': 'Teen Lunch'})['created_object_id']
	middle = {'2030-03-04': {'Lunch': [item('Nachos', 'ENTREES')]}}
	elementary = mealviewer.days

	def fetch(school, start, end):
		days = middle if school == 'ExampleMiddle' else elementary
		if school == 'ExampleMiddle' and isinstance(middle.get('error'), Exception):
			raise middle['error']
		return answer({d: b for d, b in days.items() if d != 'error' and start.isoformat() <= d <= end.isoformat()})
	monkeypatch.setattr(school_menus, 'fetch', fetch)

	# Each meal gets one school's menu; users must be real
	both = [{'school': 'ExampleElementary', 'meals': {'Lunch': meals['Kids Lunch']}, 'users': [sam]},
		{'school': 'ExampleMiddle', 'meals': {'Lunch': meals['Kids Lunch']}, 'users': [alex]}]
	assert 'already gets' in admin.put('/admin/school-menu', {'schools': both}, expect=400)['error_message']
	both[1]['meals'] = {'Lunch': teen}
	admin.put('/admin/school-menu', {'schools': [both[0], {**both[1], 'users': [999]}]}, expect=400)
	admin.put('/admin/school-menu', {'schools': both + [{'school': ''}]})
	got = admin.get('/admin/school-menu')
	assert [(s['school'], s['users']) for s in got['schools']] == [('ExampleElementary', [sam]), ('ExampleMiddle', [alex])]
	assert got['settings']['school'] == 'ExampleElementary'
	assert {'id': sam, 'name': 'Sam'} in got['users']

	r = admin.post('/admin/school-menu/sync')
	assert (r['added'], [s['school'] for s in r['schools']]) == (5, ['ExampleElementary', 'ExampleMiddle'])
	rows = {(m['day'][:10], m['section_id']): m for m in api.get('/objects/meal_plan')}
	lunch, nachos = rows[('2030-03-04', meals['Kids Lunch'])], rows[('2030-03-04', teen)]
	assert nachos['note'] == 'Nachos'
	assert lunch['basil_school_kids'] == [{'id': sam, 'name': 'Sam', 'on': True}]
	assert nachos['basil_school_kids'] == [{'id': alex, 'name': 'Alex', 'on': True}]

	# Sam brings lunch from home Monday; Alex isn't at Sam's school
	assert api.put(f"/basil/school-meals/{lunch['id']}/kids", {'kids': []}, expect=200) == {'kids': [{'id': sam, 'name': 'Sam', 'on': False}]}
	assert api.get(f"/objects/meal_plan/{lunch['id']}")['basil_school_kids'][0]['on'] is False
	assert rows[('2030-03-05', meals['Kids Lunch'])]['basil_school_kids'][0]['on'] is True
	api.put(f"/basil/school-meals/{lunch['id']}/kids", {'kids': [alex]}, expect=400)
	api.put(f"/basil/school-meals/{lunch['id']}/kids", {'kids': 'Sam'}, expect=400)
	leftovers = api.post('/objects/meal_plan', {'day': '2030-03-05', 'type': 'note', 'note': 'Soup', 'section_id': meals['Lunch']})
	api.put(f"/basil/school-meals/{leftovers['created_object_id']}/kids", {'kids': []}, expect=404)
	api.put(f"/basil/school-meals/{lunch['id']}/kids", {'kids': [sam]}, expect=200)
	assert api.get(f"/objects/meal_plan/{lunch['id']}")['basil_school_kids'][0]['on'] is True
	# Once it's done, who had it is settled
	tue = rows[('2030-03-05', meals['Kids Lunch'])]
	api.put(f"/objects/meal_plan/{tue['id']}", {'done': 1})
	assert 'done' in api.put(f"/basil/school-meals/{tue['id']}/kids", {'kids': []}, expect=400)['error_message']
	assert api.get(f"/objects/meal_plan/{tue['id']}")['basil_school_kids'][0]['on'] is True

	# Sam usually brings lunch (sabourinj/Basil#25): untagged unless someone tags them, and only the school's own
	admin.put('/admin/school-menu', {'schools': [{**both[0], 'users_off': [alex]}, both[1]]}, expect=400)
	admin.put('/admin/school-menu', {'schools': [{**both[0], 'users_off': [sam]}, both[1]]})
	assert admin.get('/admin/school-menu')['schools'][0]['users_off'] == [sam]
	# Tuesday's lunch, done before the change, still says Sam had it
	assert api.get(f"/objects/meal_plan/{tue['id']}")['basil_school_kids'][0]['on'] is True
	rows = {(m['day'][:10], m['section_id']): m for m in api.get('/objects/meal_plan')}
	assert rows[('2030-03-06', meals['Kids Lunch'])]['basil_school_kids'] == [{'id': sam, 'name': 'Sam', 'on': False}]
	assert rows[('2030-03-04', teen)]['basil_school_kids'][0]['on'] is True  # Alex's school is as it was
	# Monday was saved as the default then, so it follows the new one
	assert rows[('2030-03-04', meals['Kids Lunch'])]['basil_school_kids'][0]['on'] is False
	wed = rows[('2030-03-06', meals['Kids Lunch'])]
	assert api.put(f"/basil/school-meals/{wed['id']}/kids", {'kids': [sam]}, expect=200)['kids'][0]['on'] is True
	api.put(f"/basil/school-meals/{wed['id']}/kids", {'kids': []}, expect=200)
	admin.put('/admin/school-menu', {'schools': both})
	assert api.get(f"/objects/meal_plan/{wed['id']}")['basil_school_kids'][0]['on'] is True  # back to the default
	# One school can't be read: the other still syncs, and the status says which
	middle['error'] = GrocyError("Couldn't reach MealViewer: down", 502)
	r = admin.post('/admin/school-menu/sync')
	assert [s['ok'] for s in r['schools']] == [True, False]
	status = admin.get('/admin/school-menu')['status']
	assert status['ok'] is False and 'ExampleMiddle' in status['message']

	# The settings from before several schools are read as one
	admin.put('/admin/school-menu', {'schools': []})
	assert admin.get('/admin/school-menu')['schools'] == []
