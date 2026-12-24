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


def test_once_a_leftover_is_eaten_and_deleted_its_meals_keep_its_picture_and_its_name_stays(api, client, product):
	import base64, io, json
	from PIL import Image
	b64 = lambda s: base64.b64encode(s.encode()).decode()
	today = dt.date.today().isoformat()
	pid = _leftover(api, product, amount=1)
	img = io.BytesIO()
	Image.new('RGB', (64, 64), 'purple').save(img, format='JPEG')
	assert client.put(f"/api/files/productpictures/{b64('basil-box.jpg')}", content=img.getvalue(),
		headers={'GROCY-API-KEY': api.key, 'Content-Type': 'application/octet-stream'}).status_code == 204
	api.put(f'/objects/products/{pid}', {'picture_file_name': 'basil-box.jpg'})
	api.post('/objects/userfields', {'entity': 'meal_plan', 'name': 'picture', 'caption': 'Picture', 'type': 'file'})
	linked = _plan(api, pid, today)
	by_name = api.post('/objects/meal_plan', {'day': today, 'type': 'note', 'note': ' leftover chili '})['created_object_id']
	other = api.post('/objects/meal_plan', {'day': today, 'type': 'note', 'note': 'Pizza night'})['created_object_id']

	# Eaten, then deleted as the apps do
	api.post(f'/stock/products/{pid}/consume', {'amount': 1})
	api.delete(f'/objects/products/{pid}', expect=204)

	for meal in (linked, by_name):
		pic = api.get(f'/userfields/meal_plan/{meal}')['picture']
		assert pic
		res = client.get(f'/api/files/userfiles/{pic}?force_serve_as=picture', headers={'GROCY-API-KEY': api.key})
		assert res.status_code == 200 and res.headers['content-type'] == 'image/jpeg'
	assert not api.get(f'/userfields/meal_plan/{other}').get('picture')

	# Activity and the dashboard still name it
	texts = [i['text'] for i in api.get('/basil/activity?sources=stock')['items']]
	assert 'Used Leftover Chili' in texts and 'Added Leftover Chili' in texts
	assert not any('deleted' in t for t in texts)
	board = json.dumps(api.get('/basil/dashboard?days=30'))
	assert 'A product' not in board
	# Its log stays, but there's nothing to put back
	log = api.get(f'/objects/stock_log?query[]=product_id={pid}')
	assert {r['transaction_type'] for r in log} >= {'purchase', 'consume'}
	consume = [r for r in log if r['transaction_type'] == 'consume'][0]
	assert 'deleted' in api.post(f"/stock/bookings/{consume['id']}/undo", expect=400)['error_message']


def test_another_products_log_still_goes_with_it(api, product):
	api.post(f"/stock/products/{product['id']}/add", {'amount': 1})
	api.delete(f"/objects/products/{product['id']}", expect=204)
	assert api.get(f"/objects/stock_log?query[]=product_id={product['id']}") == []
