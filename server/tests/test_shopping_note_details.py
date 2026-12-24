"""A shopping list note's product group and store (migration 9033)."""


def test_a_note_keeps_its_group_and_store_until_they_go(api):
	group = api.post('/objects/product_groups', {'name': 'Dairy'})['created_object_id']
	store = api.post('/objects/shopping_locations', {'name': 'Corner shop'})['created_object_id']
	note = api.post('/objects/shopping_list', {'note': 'Oat milk', 'amount': 1, 'shopping_list_id': 1,
		'product_group_id': group, 'shopping_location_id': store})['created_object_id']
	row = api.get(f'/objects/shopping_list/{note}')
	assert (row['product_group_id'], row['shopping_location_id']) == (group, store)
	# Changed like any other field
	api.put(f'/objects/shopping_list/{note}', {'shopping_location_id': None}, expect=204)
	assert api.get(f'/objects/shopping_list/{note}')['shopping_location_id'] is None
	# The group deleted: the note stays, filed under nothing
	api.delete(f'/objects/product_groups/{group}', expect=204)
	row = api.get(f'/objects/shopping_list/{note}')
	assert row['note'] == 'Oat milk' and row['product_group_id'] is None
	assert 'shopping_note_details' in api.get('/system/info')['server']['features']
