"""A planned leftover (a note linked to its product) is done once the leftover is scanned out."""

import datetime as dt


def _leftover(api, product, name='Leftover Chili', amount=3):
	pid = api.post('/objects/products', {
		'name': name, 'location_id': product['location_id'], 'qu_id_purchase': product['qu_id'], 'qu_id_stock': product['qu_id'],
		'qu_id_consume': product['qu_id'], 'qu_id_price': product['qu_id'], 'leftover': 1,
	})['created_object_id']
	api.post(f'/stock/products/{pid}/add', {'amount': amount})
	return pid


def _plan(api, pid, day, note='Leftover Chili', section=None, type_='note'):
	body = {'day': day, 'type': type_, 'note': note, 'product_id': pid}
	if type_ == 'product':
		body['product_amount'] = 1
	if section:
		body['section_id'] = section
	return api.post('/objects/meal_plan', body)['created_object_id']


def _done(api, mid):
	return int(api.get(f'/objects/meal_plan/{mid}')['done'] or 0)


def test_eating_a_planned_leftover_marks_its_meal_done(api, product):
	today = dt.date.today()
	pid = _leftover(api, product)
	lunch = api.post('/objects/meal_plan_sections', {'name': 'Lunch', 'sort_number': 1})['created_object_id']
	dinner = api.post('/objects/meal_plan_sections', {'name': 'Dinner', 'sort_number': 2})['created_object_id']
	tonight = _plan(api, pid, today.isoformat(), section=dinner)
	noon = _plan(api, pid, today.isoformat(), section=lunch)
	tomorrow = _plan(api, pid, (today + dt.timedelta(days=1)).isoformat(), section=lunch)
	# The note keeps its link
	assert api.get(f'/objects/meal_plan/{noon}')['product_id'] == pid

	# One eaten: today's first meal of it is done, then the next; tomorrow's waits for tomorrow
	api.post(f'/stock/products/{pid}/consume', {'amount': 1})
	assert (_done(api, noon), _done(api, tonight), _done(api, tomorrow)) == (1, 0, 0)
	api.post(f'/stock/products/{pid}/consume', {'amount': 1})
	assert (_done(api, noon), _done(api, tonight), _done(api, tomorrow)) == (1, 1, 0)
	api.post(f'/stock/products/{pid}/consume', {'amount': 1})
	assert _done(api, tomorrow) == 0

	# Once it's all eaten, the apps delete the leftover: its planned notes stay, by name
	api.delete(f'/objects/products/{pid}', expect=204)
	assert api.get(f'/objects/meal_plan/{tomorrow}')['note'] == 'Leftover Chili'


def test_thrown_out_or_not_a_leftover_leaves_the_plan(api, product):
	today = dt.date.today().isoformat()
	pid = _leftover(api, product)
	meal = _plan(api, pid, today)
	api.post(f'/stock/products/{pid}/consume', {'amount': 1, 'spoiled': True})
	assert _done(api, meal) == 0

	# A product that isn't a leftover, planned as itself: using some isn't eating that meal
	api.post(f"/stock/products/{product['id']}/add", {'amount': 2})
	milk = _plan(api, product['id'], today, type_='product')
	api.post(f"/stock/products/{product['id']}/consume", {'amount': 1})
	assert _done(api, milk) == 0


def test_a_leftover_planned_as_a_product_is_done_too(api, product):
	pid = _leftover(api, product)
	meal = _plan(api, pid, dt.date.today().isoformat(), type_='product')
	api.post(f'/stock/products/{pid}/consume', {'amount': 1})
	assert _done(api, meal) == 1
