"""School menus from Nutrislice, SchoolCafé, Health-e Pro and a calendar (services/menu_sources.py). Each
service is faked with answers shaped like its real ones, for a made-up school."""

import datetime as dt
import json

import httpx
import pytest

from basil_server.errors import GrocyError
from basil_server.services import menu_sources, school_menus
from test_web import session_api

TODAY = dt.date(2030, 3, 4)  # a Monday


def food(name):
	return {'food': {'name': name}}


def section(text):
	return {'is_section_title': True, 'text': text}


NUTRISLICE = {
	'https://example.api.nutrislice.com/menu/api/schools/': [
		{'slug': 'other-school', 'name': 'Other School', 'active_menu_types': []},
		{'slug': 'example-elementary', 'name': 'Example Elementary', 'active_menu_types': [
			{'slug': 'breakfast', 'name': 'Breakfast'}, {'slug': 'k-5-lunch', 'name': 'K-5 Lunch'},
			{'slug': 'snack', 'name': 'After School Snack'}]}],
	'https://example.api.nutrislice.com/menu/api/weeks/school/example-elementary/menu-type/k-5-lunch/2030/03/03/': {'days': [
		{'date': '2030-03-03', 'menu_items': []},
		{'date': '2030-03-04', 'menu_items': [section('Entree'), food('Cheese Pizza'), food('Veggie Wrap'),
			section('Veggies'), food('Carrot Sticks'), section('Milk'), food('1% Milk')]},
		{'date': '2030-03-05', 'menu_items': [{'is_holiday': True, 'text': 'No School'}]},
		{'date': '2030-03-06', 'menu_items': [section('Entree'), food('Tacos'), section('Fruits'), food('Apple')]}]},
	'https://example.api.nutrislice.com/menu/api/weeks/school/example-elementary/menu-type/breakfast/2030/03/03/': {'days': [
		{'date': '2030-03-04', 'menu_items': [section('Breakfast Entree'), food('Waffles')]}]},
}

SCHOOLCAFE = {
	'GetISDByShortName': lambda p: [{'ISDId': 'district-1'}] if p['shortname'].upper() == 'EXAMPLEISD' else [],
	'GetSchoolsList': lambda p: [{'SchoolId': 'school-1', 'SchoolName': 'EXAMPLE ELEMENTARY'},
		{'SchoolId': 'school-2', 'SchoolName': 'EXAMPLE MIDDLE'}, {'SchoolId': 'school-3', 'SchoolName': 'NORTH HIGH'}],
	'GetMealType': lambda p: [{'MealTypeDescription': 'Breakfast'}, {'MealTypeDescription': 'Lunch'},
		{'MealTypeDescription': 'Snack'}],
	'GetServiceLine': lambda p: [{'ServingLineDescription': 'Main Line'}, {'ServingLineDescription': 'Grab and Go'}],
	'CalendarView/GetWeeklyMenuitems': lambda p: {
		'03/04/2030': {'ENTREE': [{'MenuItemDescription': 'Chicken Tenders', 'Category': 'Entree', 'DisplayOrder': 2},
			{'MenuItemDescription': 'Corn Dog', 'Category': 'Entree', 'DisplayOrder': 1}],
			'VEGETABLE': [{'MenuItemDescription': 'Green Beans', 'Category': 'Vegetable', 'DisplayOrder': 3}]},
		'3/5/2030': {},
		'03/06/2030': {'ENTREE': [{'MenuItemDescription': 'TBD', 'ServingDate': '0001-01-01T00:00:00'}]},
	} if p['ServingDate'] == '03/04/2030' and p['MealType'] == 'Lunch' and p['ServingLine'] == 'Main Line' else {},
}


def recipe(name, item, weight):
	return {'type': 'recipe', 'name': name, 'item': item, 'weight': weight}


HEALTHEPRO = {
	'https://menus.healthepro.com/api/organizations/1/sites/2/menus/': {'data': [
		{'id': 4, 'name': 'Elementary Breakfast'}, {'id': 3, 'name': 'Elementary Lunch'}, {'id': 7, 'name': 'Hot Meals', 'meal_type_id': 2},
		{'id': 5, 'name': 'Snack', 'meal_type_id': 9}]},
	'https://menus.healthepro.com/api/organizations/1/sites/list': {'data': [{'id': 2, 'name': 'Example Elementary'}]},
	'https://menus.healthepro.com/api/organizations/1/menus/3/year/2030/month/3/date_overwrites': {'data': [
		{'day': '2030-03-04', 'setting': json.dumps({'current_display': [
			recipe('Milk', 12, 9), {'type': 'category', 'name': 'Lunch Entree', 'weight': 0}, recipe('Chicken Nuggets', 10, 1),
			{'type': 'category', 'name': 'Vegetables', 'weight': 2}, recipe('Peas', 11, 3)], 'daily_meal_items': [12]})},
		{'day': '2030-03-05', 'setting': json.dumps({'days_off': {'status': 1, 'name': 'Holiday'}})},
		{'day': '2030-02-28', 'setting': json.dumps({'current_display': [recipe('Old', 1, 0)]})}]},
}

ICAL = '''BEGIN:VCALENDAR\r
VERSION:2.0\r
X-WR-CALNAME:Example Elementary Lunch\r
BEGIN:VEVENT\r
DTSTART;VALUE=DATE:20300304\r
SUMMARY:Lunch\r
DESCRIPTION:\U0001f355 Cheese Pizza\\nor\\nVeggie Burger\\nOn the side:\\nChocolate Milk\\nMixed Veg\r
 gies\\nAll meals are served with a choice of milk and fruit as required by the guidelines of the program\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;VALUE=DATE:20300305\r
SUMMARY:No School - Teacher Workday\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;VALUE=DATE:20300306\r
SUMMARY:Breakfast\r
DESCRIPTION:Pancakes\\, Sausage\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;VALUE=DATE:20300306\r
SUMMARY:Tacos / Rice\r
END:VEVENT\r
BEGIN:VEVENT\r
DTSTART;VALUE=DATE:20300401\r
SUMMARY:Out of range\r
END:VEVENT\r
END:VCALENDAR\r
'''


class FakeWeb:
	"""Answers as the services do; anything else is a 404."""

	def __init__(self):
		self.asked = []
		self.down = False

	def __call__(self, url, params=None):
		self.asked.append((url, params))
		req = httpx.Request('GET', url)
		if self.down:
			raise httpx.ConnectError('down', request=req)
		if url in NUTRISLICE:
			return httpx.Response(200, json=NUTRISLICE[url], request=req)
		if url.startswith('https://example.api.nutrislice.com/menu/api/weeks/'):
			# A week not published yet, as over a break
			return httpx.Response(404, json={'detail': 'Not found.'}, request=req)
		if url.startswith(menu_sources.SCHOOLCAFE_API):
			answer = SCHOOLCAFE.get(url[len(menu_sources.SCHOOLCAFE_API):])
			if answer:
				return httpx.Response(200, json=answer(params or {}), request=req)
		if url in HEALTHEPRO:
			return httpx.Response(200, json=HEALTHEPRO[url], request=req)
		if url.startswith('https://menus.healthepro.com/api/organizations/1/menus/'):
			return httpx.Response(400, json={'message': 'not published'}, request=req)
		if url == 'https://example.org/lunch.ics':
			return httpx.Response(200, text=ICAL, request=req)
		if url == 'https://example.org/page':
			return httpx.Response(200, text='<html>a page</html>', request=req)
		return httpx.Response(404, request=req)


@pytest.fixture
def web(monkeypatch):
	fake = FakeWeb()
	monkeypatch.setattr(menu_sources, 'http_get', fake)
	monkeypatch.setattr(school_menus, '_today', lambda: TODAY)
	return fake


@pytest.fixture
def admin(client):
	return session_api(client)


@pytest.fixture
def meals(api):
	return {name: api.post('/objects/meal_plan_sections', {'name': name})['created_object_id']
		for name in ('Breakfast', 'Kids Lunch')}


def plan(api, section):
	return {m['day'][:10]: m['note'] for m in api.get('/objects/meal_plan') if m['section_id'] == section}


def notes(menu, block='Lunch'):
	return {d: school_menus.main_dishes(b[block]) for d, b in menu.items() if block in b}


def read(service, school, building=None, blocks=None, end=TODAY + dt.timedelta(days=13)):
	src = school_menus.resolve(service, school, building)
	return src, school_menus.read({'service': service, 'school': src['school'], 'source': src}, TODAY, end, blocks=blocks)


def test_nutrislice(web):
	src, (name, menu) = read('nutrislice', 'https://example.nutrislice.com/menu/example-elementary')
	assert name == 'Example Elementary'
	assert src['menus'] == {'Breakfast': 'breakfast', 'Lunch': 'k-5-lunch'}
	# Sections are the types; a holiday is a day off; Sunday before today isn't asked about
	assert menu['2030-03-04']['Lunch'] == [('Cheese Pizza', 'ENTREE'), ('Veggie Wrap', 'ENTREE'),
		('Carrot Sticks', 'VEGGIES'), ('1% Milk', 'MILK')]
	assert notes(menu) == {'2030-03-04': 'Cheese Pizza / Veggie Wrap', '2030-03-05': None, '2030-03-06': 'Tacos'}
	assert menu['2030-03-04']['Breakfast'] == [('Waffles', 'BREAKFAST ENTREE')]
	# Today to the Sunday two weeks on: three Sunday-to-Saturday weeks, for each of two menus
	assert len([u for u, _ in web.asked if '/weeks/' in u]) == 6

	# A menu page names its type; just one block read
	src, (_, menu) = read('nutrislice', 'example.nutrislice.com/menu/example-elementary/k-5-lunch', blocks=['Lunch'])
	assert src['school'] == 'https://example.nutrislice.com/menu/example-elementary/k-5-lunch'
	assert all(set(b) == {'Lunch'} for b in menu.values())

	for bad in ('https://example.com/menu', 'https://www.nutrislice.com/menu/x', 'https://example.nutrislice.com/menu/no-such-school',
			'https://other.nutrislice.com/menu/example-elementary', 'https://example.nutrislice.com/menu/other-school'):
		with pytest.raises(GrocyError) as ex:
			school_menus.resolve('nutrislice', bad)
		assert ex.value.status == 400, bad


def test_schoolcafe(web):
	src, (name, menu) = read('schoolcafe', 'https://www.schoolcafe.com/EXAMPLEISD', 'example elementary')
	assert (src['school'], src['building'], name) == ('EXAMPLEISD', 'Example Elementary', 'Example Elementary')
	assert src['lines'] == {'Breakfast': {'meal_type': 'Breakfast', 'line': 'Main Line'},
		'Lunch': {'meal_type': 'Lunch', 'line': 'Main Line'}}
	# In display order; an empty day (a holiday or not published) and year-1 placeholders say nothing
	assert menu['2030-03-04']['Lunch'] == [('Corn Dog', 'ENTREE'), ('Chicken Tenders', 'ENTREE'), ('Green Beans', 'VEGETABLE')]
	assert notes(menu) == {'2030-03-04': 'Corn Dog / Chicken Tenders'}
	asked = [p for u, p in web.asked if u.endswith('GetWeeklyMenuitems')]
	assert {p['ServingDate'] for p in asked} == {'03/04/2030', '03/11/2030'}

	# A short name and a part of the school's name are enough when only one matches
	assert school_menus.resolve('schoolcafe', 'exampleisd', 'North')['school_id'] == 'school-3'
	with pytest.raises(GrocyError, match='More than one'):
		school_menus.resolve('schoolcafe', 'EXAMPLEISD', 'Example')
	with pytest.raises(GrocyError, match='no school called'):
		school_menus.resolve('schoolcafe', 'EXAMPLEISD', 'South')
	with pytest.raises(GrocyError, match='no district'):
		school_menus.resolve('schoolcafe', 'OTHERISD', 'Example Elementary')
	with pytest.raises(GrocyError, match='name too'):
		school_menus.resolve('schoolcafe', 'EXAMPLEISD')


def test_healthepro(web):
	src, (name, menu) = read('healthepro', 'https://menus.healthepro.com/organizations/1/sites/2/menus/3',
		end=dt.date(2030, 4, 1))
	assert name == 'Example Elementary'
	assert src['menus'] == {'Lunch': 3, 'Breakfast': 4}  # the one asked for first; "Hot Meals" is a second lunch
	# In weight order under their categories; milk, served every day, left out; April isn't published (400)
	assert menu['2030-03-04']['Lunch'] == [('Chicken Nuggets', 'LUNCH ENTREE'), ('Peas', 'VEGETABLES')]
	assert notes(menu) == {'2030-03-04': 'Chicken Nuggets', '2030-03-05': None}
	assert 'Breakfast' not in menu['2030-03-04']  # its months aren't published either

	# Without a menu: the site's own, by name or meal type
	assert school_menus.resolve('healthepro', 'menus.healthepro.com/organizations/1/sites/2')['menus'] == {'Breakfast': 4, 'Lunch': 3}
	with pytest.raises(GrocyError, match='Health-e Pro'):
		school_menus.resolve('healthepro', 'https://menus.healthepro.com/organizations/1')
	with pytest.raises(GrocyError, match='no such school'):
		school_menus.resolve('healthepro', 'https://menus.healthepro.com/organizations/9/sites/9')


def test_a_calendar(web):
	src, (name, menu) = read('ical', 'webcal://example.org/lunch.ics')
	assert (src['school'], name) == ('https://example.org/lunch.ics', 'Example Elementary Lunch')
	# The description's dishes, without "or", headers, emoji or the long note; the folded line joined
	assert menu['2030-03-04']['Lunch'] == [('Cheese Pizza', ''), ('Veggie Burger', ''), ('Chocolate Milk', ''), ('Mixed Veggies', '')]
	assert menu['2030-03-05'] == {'Lunch': []}  # no school
	# Breakfast by its title; a title that's the dishes; out of range left out
	assert menu['2030-03-06'] == {'Breakfast': [('Pancakes', ''), ('Sausage', '')], 'Lunch': [('Tacos', ''), ('Rice', '')]}
	assert '2030-04-01' not in menu
	# Without types, the sides are guessed by their last word: "Veggie Burger" stays
	assert notes(menu) == {'2030-03-04': 'Cheese Pizza / Veggie Burger', '2030-03-05': None, '2030-03-06': 'Tacos / Rice'}

	assert menu_sources.ical_items('Lunch', 'Hamburger, Fries • Ketchup') == ['Hamburger', 'Fries', 'Ketchup']
	# Wrapped dishes joined; vegetables and fruit named as such are sides
	items = menu_sources.ical_items('Lunch', 'Saucy Chicken Chunks\nw/Roll\nHot Dog\nGlazed Carrots\nChilled Pears\nOven Potatoes')
	assert items == ['Saucy Chicken Chunks w/Roll', 'Hot Dog', 'Glazed Carrots', 'Chilled Pears', 'Oven Potatoes']
	assert school_menus.main_dishes([(i, '') for i in items]) == 'Saucy Chicken Chunks w/Roll / Hot Dog'
	assert menu_sources.ical_items('Winter Break', '') is None
	assert menu_sources.ical_items('Example Elementary Lunch', '', 'Example Elementary Lunch') == []
	for bad, why in (('example.org/lunch.ics', 'link'), ('https://example.org/page', 'isn’t a calendar'),
			('https://example.org/gone.ics', 'no calendar')):
		with pytest.raises(GrocyError, match=why):
			school_menus.resolve('ical', bad)


def test_unreachable_and_unknown(web):
	web.down = True
	with pytest.raises(GrocyError) as ex:
		school_menus.resolve('nutrislice', 'https://example.nutrislice.com/menu/example-elementary')
	assert ex.value.status == 502 and 'Nutrislice' in ex.value.message
	with pytest.raises(GrocyError, match='menu service'):
		school_menus.resolve('linq', 'anything')


def test_types_are_words(web):
	side = school_menus._is_side
	assert all(side(t) for t in ('VEGGIES', 'FRUITS', 'VARIETY OF MILK', 'FRUIT JUICE', 'SIDES', 'CONDIMENTS', 'DESSERTS', 'BEVERAGES'))
	assert not any(side(t) for t in ('ENTREE', 'LUNCH ENTREE', 'MAIN', 'COMMUNITY', 'GRAINS', ''))


def test_an_admin_sets_up_nutrislice(api, admin, meals, web):
	got = admin.get('/admin/school-menu')
	assert {s['id'] for s in got['services']} == {'mealviewer', 'nutrislice', 'schoolcafe', 'healthepro', 'ical'}
	assert next(s for s in got['services'] if s['id'] == 'ical')['typed'] is False
	assert next(s for s in got['services'] if s['id'] == 'schoolcafe')['building'] is True

	# Its types, before it's saved
	types = admin.get('/admin/school-menu/types?service=nutrislice&school=https://example.nutrislice.com/menu/example-elementary')
	assert types['service'] == 'nutrislice' and types['typed'] and types['school_name'] == 'Example Elementary'
	kinds = {t['type']: t for t in types['types']}
	assert kinds['ENTREE']['shown'] and kinds['VEGGIES']['side'] and kinds['FRUITS']['side']

	admin.put('/admin/school-menu', {'service': 'nutrislice', 'school': 'https://example.nutrislice.com/menu/example-elementary',
		'meals': {'Lunch': meals['Kids Lunch'], 'Breakfast': meals['Breakfast']}})
	s = admin.get('/admin/school-menu')['settings']
	assert (s['service'], s['school'], s['source']['slug']) == ('nutrislice', 'https://example.nutrislice.com/menu/example-elementary',
		'example-elementary')
	asked = len(web.asked)
	r = admin.post('/admin/school-menu/sync')
	assert r == {'service': 'nutrislice', 'school': 'https://example.nutrislice.com/menu/example-elementary',
		'school_name': 'Example Elementary', 'added': 3, 'updated': 0, 'removed': 0, 'school_days': 2}
	assert not any(u.endswith('/schools/') for u, _ in web.asked[asked:])  # the school isn't looked up again
	assert plan(api, meals['Kids Lunch']) == {'2030-03-04': 'Cheese Pizza / Veggie Wrap', '2030-03-06': 'Tacos'}
	assert plan(api, meals['Breakfast']) == {'2030-03-04': 'Waffles'}
	assert admin.get('/admin/school-menu/types')['service'] == 'nutrislice'


def test_an_admin_sets_up_schoolcafe_and_a_calendar(api, admin, meals, web):
	admin.put('/admin/school-menu', {'service': 'schoolcafe', 'school': 'EXAMPLEISD', 'meals': {'Lunch': meals['Kids Lunch']}}, expect=400)
	admin.put('/admin/school-menu', {'service': 'schoolcafe', 'school': 'EXAMPLEISD', 'building': 'example elementary',
		'meals': {'Lunch': meals['Kids Lunch']}})
	s = admin.get('/admin/school-menu')['settings']
	assert (s['service'], s['school'], s['building']) == ('schoolcafe', 'EXAMPLEISD', 'Example Elementary')
	admin.post('/admin/school-menu/sync')
	assert plan(api, meals['Kids Lunch']) == {'2030-03-04': 'Corn Dog / Chicken Tenders'}

	# A calendar has no types to choose
	types = admin.get('/admin/school-menu/types?service=ical&school=https://example.org/lunch.ics')
	assert types['typed'] is False and types['types'] == []
	admin.put('/admin/school-menu', {'service': 'ical', 'school': 'https://example.org/lunch.ics', 'meals': {'Lunch': meals['Kids Lunch']}})
	assert admin.get('/admin/school-menu')['settings']['building'] is None
	r = admin.post('/admin/school-menu/sync')
	assert (r['service'], r['school_name']) == ('ical', 'Example Elementary Lunch')
	# Monday's is the calendar's now; Wednesday's added
	assert plan(api, meals['Kids Lunch']) == {'2030-03-04': 'Cheese Pizza / Veggie Burger', '2030-03-06': 'Tacos / Rice'}

	admin.put('/admin/school-menu', {'service': 'linq', 'school': 'x', 'meals': {'Lunch': meals['Kids Lunch']}}, expect=400)
	web.down = True
	admin.post('/admin/school-menu/sync', expect=502)
	admin.get('/admin/school-menu/types?service=ical&school=https://example.org/lunch.ics', expect=502)
