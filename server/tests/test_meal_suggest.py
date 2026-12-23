"""A meal period that isn't suggested (migration 9027): Plan offers no chip to fill it."""


def test_a_meal_period_can_stop_being_suggested(api):
	assert 'meal_suggest' in api.get('/system/info')['server']['features']
	snack = api.post('/objects/meal_plan_sections', {'name': 'Snack', 'sort_number': 5})['created_object_id']
	assert api.get(f'/objects/meal_plan_sections/{snack}')['suggest'] == 1
	api.put(f'/objects/meal_plan_sections/{snack}', {'suggest': False})
	assert api.get(f'/objects/meal_plan_sections/{snack}')['suggest'] == 0
	api.put(f'/objects/meal_plan_sections/{snack}', {'suggest': 'maybe'}, expect=400)
