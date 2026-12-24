"""Recipe requests (migration 9032, services/recipe_requests.py): once each, until marked done on the plan."""
from conftest import Api


def _user(api, client, name):
	api.post('/users', {'username': name, 'password': name * 3, 'first_name': name.title()}, expect=204)
	uid = [u for u in api.get('/users') if u['username'] == name][0]['id']
	key = api.post('/admin/api-keys', {'user_id': uid, 'description': 'test'})['api_key']
	return uid, Api(client, key)


def _person(api, client, username, first, last):
	api.post('/users', {'username': username, 'password': username * 3, 'first_name': first, 'last_name': last}, expect=204)
	uid = [u for u in api.get('/users') if u['username'] == username][0]['id']
	return Api(client, api.post('/admin/api-keys', {'user_id': uid, 'description': 'test'})['api_key'])


def test_names_are_first_names_with_a_last_initial_when_shared(api, client):
	tacos = _recipe(api, 'Tacos')
	for username, first, last in [('samk', 'Sam', 'Kim'), ('saml', 'Sam', 'Lee'), ('ava', 'Ava', 'Ng')]:
		_person(api, client, username, first, last).put(f'/basil/recipes/{tacos}/request', expect=200)
	assert api.get('/basil/recipes/requests')['requests'][0]['by'] == ['Ava', 'Sam K.', 'Sam L.']
	# Two with the same initial too: their full last names
	_person(api, client, 'samkent', 'Sam', 'Kent').put(f'/basil/recipes/{tacos}/request', expect=200)
	assert api.get('/basil/recipes/requests')['requests'][0]['by'] == ['Ava', 'Sam Kent', 'Sam Kim', 'Sam L.']


def _recipe(api, name):
	return api.post('/objects/recipes', {'name': name, 'base_servings': 1, 'type': 'normal'})['created_object_id']


def test_each_person_asks_once_and_the_most_wanted_come_first(api, client):
	tacos, soup = _recipe(api, 'Tacos'), _recipe(api, 'Soup')
	_, sam = _user(api, client, 'sam')
	_, ava = _user(api, client, 'ava')
	assert api.get('/basil/recipes/requests') == {'requests': []}
	assert sam.put(f'/basil/recipes/{soup}/request', expect=200) == {'recipe_id': soup, 'count': 1, 'mine': True, 'by': []}
	# Asking again changes nothing
	assert sam.put(f'/basil/recipes/{soup}/request', expect=200)['count'] == 1
	sam.put(f'/basil/recipes/{tacos}/request', expect=200)
	ava.put(f'/basil/recipes/{tacos}/request', expect=200)
	got = ava.get('/basil/recipes/requests')['requests']
	assert [(r['recipe_id'], r['count'], r['mine']) for r in got] == [(tacos, 2, True), (soup, 1, False)]
	assert got[0]['by'] == ['Sam']  # everyone but the caller
	assert api.get('/basil/recipes/requests')['requests'][0]['by'] == ['Ava', 'Sam']
	assert 'recipe_requests' in api.get('/system/info')['server']['features']


def test_taking_back_ones_own_leaves_the_others(api, client):
	tacos = _recipe(api, 'Tacos')
	_, sam = _user(api, client, 'sam')
	_, ava = _user(api, client, 'ava')
	sam.put(f'/basil/recipes/{tacos}/request', expect=200)
	ava.put(f'/basil/recipes/{tacos}/request', expect=200)
	assert sam.delete(f'/basil/recipes/{tacos}/request', expect=200) == {'recipe_id': tacos, 'count': 1, 'mine': False, 'by': ['Ava']}
	assert ava.delete(f'/basil/recipes/{tacos}/request', expect=200)['count'] == 0
	assert api.get('/basil/recipes/requests') == {'requests': []}


def test_marked_done_on_the_plan_clears_them_and_nothing_else_does(api, client):
	tacos, soup = _recipe(api, 'Tacos'), _recipe(api, 'Soup')
	_, sam = _user(api, client, 'sam')
	sam.put(f'/basil/recipes/{tacos}/request', expect=200)
	sam.put(f'/basil/recipes/{soup}/request', expect=200)
	# Planned, or its servings changed, it stays requested
	plan = api.post('/objects/meal_plan', {'day': '2026-12-24', 'type': 'recipe', 'recipe_id': tacos, 'recipe_servings': 2})['created_object_id']
	api.put(f'/objects/recipes/{tacos}', {'desired_servings': 3})
	assert len(api.get('/basil/recipes/requests')['requests']) == 2
	# Marked done, it's settled; soup's stays
	api.put(f'/objects/meal_plan/{plan}', {'done': 1})
	assert [r['recipe_id'] for r in api.get('/basil/recipes/requests')['requests']] == [soup]
	# ...and can be asked for again
	assert sam.put(f'/basil/recipes/{tacos}/request', expect=200)['count'] == 1
	# A plan entry added already done settles it too
	api.post('/objects/meal_plan', {'day': '2026-12-20', 'type': 'recipe', 'recipe_id': tacos, 'recipe_servings': 1, 'done': 1})
	assert [r['recipe_id'] for r in api.get('/basil/recipes/requests')['requests']] == [soup]


def test_deleting_the_recipe_or_person_takes_theirs(api, client):
	tacos, soup = _recipe(api, 'Tacos'), _recipe(api, 'Soup')
	sid, sam = _user(api, client, 'sam')
	_, ava = _user(api, client, 'ava')
	sam.put(f'/basil/recipes/{tacos}/request', expect=200)
	ava.put(f'/basil/recipes/{soup}/request', expect=200)
	api.delete(f'/objects/recipes/{tacos}')
	assert [r['recipe_id'] for r in api.get('/basil/recipes/requests')['requests']] == [soup]
	ava.put(f'/basil/recipes/{soup}/request', expect=200)
	sam.put(f'/basil/recipes/{soup}/request', expect=200)
	api.delete(f'/users/{sid}')
	assert api.get('/basil/recipes/requests')['requests'][0]['by'] == ['Ava']


def test_needs_view_on_recipes_and_a_real_recipe(api, client):
	tacos = _recipe(api, 'Tacos')
	uid, sam = _user(api, client, 'sam')
	api.put(f'/admin/users/{uid}/modules', {'modules': {'recipes': 'view'}}, expect=200)
	assert sam.put(f'/basil/recipes/{tacos}/request', expect=200)['mine'] is True  # View is enough
	api.put(f'/admin/users/{uid}/modules', {'modules': {'recipes': 'none'}}, expect=200)
	sam.get('/basil/recipes/requests', expect=403)
	sam.put(f'/basil/recipes/{tacos}/request', expect=403)
	api.put(f'/basil/recipes/9999/request', expect=404)
