"""A meal plan entry's Instructions, AI Generated and Picture as columns (migration 9039, services/meal_fields.py)."""

import base64
import sqlite3

from basil_server import db as db_module
from basil_server.config import Config
from basil_server.db import migrate
from basil_server.services.meal_fields import userfile_name


def b64(s: str) -> str:
	return base64.b64encode(s.encode()).decode()


def test_meal_plan_rows_have_the_columns(api):
	assert 'meal_fields' in api.get('/system/info')['server']['features']
	plain = api.post('/objects/meal_plan', {'day': '2026-12-28', 'type': 'note', 'note': 'Pizza night'})['created_object_id']
	row = api.get(f'/objects/meal_plan/{plain}')
	assert (row['instructions'], row['ai_generated'], row['picture_file_name']) == (None, 0, None)

	idea = api.post('/objects/meal_plan', {'day': '2026-12-28', 'type': 'note', 'note': 'Chili night',
		'instructions': 'Brown the beef.\nSimmer.', 'ai_generated': 1, 'picture_file_name': 'basil-chili.jpg'})['created_object_id']
	row = api.get(f'/objects/meal_plan/{idea}')
	assert (row['instructions'], row['ai_generated'], row['picture_file_name']) == \
		('Brown the beef.\nSimmer.', 1, 'basil-chili.jpg')
	api.put(f'/objects/meal_plan/{idea}', {'instructions': 'Simmer.'})
	assert api.get(f'/objects/meal_plan/{idea}')['instructions'] == 'Simmer.'
	assert [m['id'] for m in api.get('/objects/meal_plan', params={'query[]': 'ai_generated=1'})] == [idea]


def test_userfile_name():
	assert userfile_name(b64('basil-abc.jpg') + '_' + b64('Chili night.jpg')) == 'basil-abc.jpg'
	assert userfile_name(b64('photo.png')) == 'photo.png'
	# A name whose base64 needs no padding: the "_" still ends it
	assert userfile_name(b64('abc.jpg') + '_' + b64('x.jpg')) == 'abc.jpg'
	assert userfile_name('') is None and userfile_name(None) is None
	assert userfile_name('not base64!') is None
	assert userfile_name(b64('../secret.jpg')) is None


def test_migration_9039_copies_the_custom_fields(tmp_path, monkeypatch):
	"""A server whose apps kept these in meal_plan custom fields: 9039 copies the values, the fields stay."""
	config = Config(tmp_path / 'data')
	monkeypatch.setattr(db_module, 'PHP_MIGRATIONS', db_module.PHP_MIGRATIONS - {9039})
	migrate(config)
	monkeypatch.undo()
	con = sqlite3.connect(config.db_path)
	try:
		assert 'instructions' not in {r[1] for r in con.execute('PRAGMA table_info(meal_plan)')}

		def meal(note):
			return con.execute("INSERT INTO meal_plan (day, type, note) VALUES ('2026-12-20', 'note', ?)", [note]).lastrowid

		chili, soup, toast = meal('Chili'), meal('Soup'), meal('Toast')

		def field(name, caption, type_):
			return con.execute("INSERT INTO userfields (entity, name, caption, type) VALUES ('meal_plan', ?, ?, ?)",
				[name, caption, type_]).lastrowid

		steps = field('steps', 'Instructions', 'text-multi-line')  # matched by its caption
		ai = field('ai_generated', 'AI Generated', 'checkbox')
		picture = field('picture', 'Picture', 'image')
		field('instructions', 'Instructions', 'checkbox')  # wrong type: ignored
		for field_id, entry, value in (
				(steps, chili, ' Brown the beef. '), (steps, toast, ''),
				(ai, chili, '1'), (ai, soup, '0'),
				(picture, chili, b64('basil-chili.jpg') + '_' + b64('Chili.jpg')), (picture, soup, 'garbage!'),
				(picture, 999, b64('basil-gone.jpg'))):  # an entry since deleted
			con.execute('INSERT INTO userfield_values (field_id, object_id, value) VALUES (?, ?, ?)', [field_id, str(entry), value])
		con.commit()
	finally:
		con.close()

	assert migrate(config) == 1
	con = sqlite3.connect(config.db_path)
	try:
		got = {r[0]: r[1:] for r in con.execute('SELECT id, instructions, ai_generated, picture_file_name FROM meal_plan')}
		assert got == {
			chili: ('Brown the beef.', 1, 'basil-chili.jpg'),
			soup: (None, 0, None),
			toast: (None, 0, None),
		}
		# The custom fields and their values stay
		assert con.execute("SELECT COUNT(*) FROM userfields WHERE entity = 'meal_plan'").fetchone()[0] == 4
		assert con.execute('SELECT COUNT(*) FROM userfield_values').fetchone()[0] == 6  # grocy drops the empty one on insert
		con.execute("INSERT INTO meal_plan (day, type, note, ai_generated) VALUES ('2026-12-21', 'note', 'x', 2)")
		raise AssertionError('ai_generated takes only 0 and 1')
	except sqlite3.IntegrityError:
		pass
	finally:
		con.close()
