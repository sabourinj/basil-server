"""School menus into the meal plan: each school day's lunch (or breakfast) as a note in the meal it's for,
such as Kids Lunch. From MealViewer (here), or Nutrislice, SchoolCafé, Health-e Pro or a calendar link
(services/menu_sources.py); "service" in the settings says which, MealViewer when it's missing.

MealViewer (schools.mealviewer.com) publishes many US school districts' menus. Its site reads them from a
JSON API that needs no key: api.mealviewer.com/api/v4/school/<school>/<from>/<to>/, dates as MM-DD-YYYY,
where <school> is the name at the end of the school's page address
(schools.mealviewer.com/school/ExampleElementary). It isn't documented, so this reads it defensively.

The settings live in basil-settings.json under "school_menu": {"school": "ExampleElementary",
"meals": {"Lunch": <meal_plan_sections.id>, "Breakfast": <id>}, "show_types": ["ENTREES", "COMMUNITY"]},
set on the admin page (with "service", and for the other sources "source": the ids resolve() found, and
"building", the school's name within its district, for SchoolCafé); a MealViewer block (Lunch, Breakfast) with no meal isn't added. show_types are the
item types whose items go in the note; without it, every type that isn't a side does. The last sync's
outcome is kept under "school_menu_status".

What a sync does, for today and the 13 days after:

* A day's note is its main dishes only, not the sides schools list with them: "Chicken Fingers",
  "Cheese Pizza / Pepperoni Pizza". MealViewer has no main-dish flag: each item has a type that the
  district names itself (ENTREES, VEGETABLES, Community...). types() lists the ones a school uses, with
  examples, and the admin picks which show; until then, a main is anything not typed as a side
  (vegetables, fruit, milk and the like). A day with none of them gets its first item.
* Days off aren't empty in MealViewer: they hold one item typed MISCELLANEOUS, such as "Winter Break",
  "Martin Luther King Day" or "No Breakfast/Lunch". Those items are left out, so those days get nothing.
* It adds a note only to a meal with nothing planned that day: a lunch packed from home stays as it is.
* It remembers the entries it made (basil_school_menus, migration 9020). When the menu changes it
  rewrites its own note; when a day becomes a day off it removes its note. An entry a person edited
  is theirs: it's left alone. One a person deleted is hidden for that day (migration 9021): it isn't
  added back, but show() puts it back, with what the school serves that day by then.

The apps tell a school meal by "basil_school": true on its /api/objects/meal_plan row (mark()). It stays on
its day and in its meal, since the school sets those: check_edit() refuses to move it.

The server syncs every 6 hours, and right after the settings change (start()). Activity says the entries a
sync adds came from VIA ("School menus"), with no person: basil_activity_origin has it for the entries added
since Activity could filter by device, and services/activity.py tells older ones by basil_school_menus.
"""

from __future__ import annotations

import datetime as dt
import json
import logging
import re
import threading

import httpx

from ..config import VERSION
from ..db import Database
from ..errors import GrocyError, NotFound
from .common import now
from .menu_sources import SOURCES

log = logging.getLogger('basil_server')

API = 'https://api.mealviewer.com/api/v4/school/{school}/{start}/{end}/'
DAYS = 14
EVERY_SECONDS = 6 * 3600
FIRST_AFTER_SECONDS = 30
# Item types that are sides, not mains (upper-cased, without a final S): a type is a side when any of its
# words is one, e.g. VEGGIES, VARIETY OF MILK, MAIN ENTREE SIDE, FRUIT JUICE
SIDE_TYPES = {'VEGETABLE', 'VEG', 'VEGGIE', 'VEGGY', 'FRUIT', 'JUICE', 'MILK', 'BEVERAGE', 'DRINK', 'CONDIMENT', 'SIDE',
	'SAUCE', 'DESSERT', 'SNACK', 'TREAT', 'OTHER', 'EXTRA'}
SCHOOL_NAME = re.compile(r'^[A-Za-z0-9_-]{2,100}$')
MAX_MAINS = 3
# How Activity says an entry was added, in place of a person's device (services/activity.py)
VIA = 'School menus'
SERVICES = {'mealviewer': {'label': 'MealViewer', 'typed': True}, **SOURCES}

_lock = threading.Lock()
_wake = threading.Event()
_thread: threading.Thread | None = None


def _today() -> dt.date:
	return dt.date.today()


def _now() -> dt.datetime:
	return dt.datetime.now()


# ------------------------------------------------------------------ settings

def schools(config) -> list[dict]:
	"""Each school whose menu goes in the meal plan: {"service", "school", "building", "meals": {block name:
	section id}, "show_types", "source", "users": [the user ids who eat there], "users_off": [those of them
	whose school meals come untagged]}. Before 0.8.8 there was one,
	"school_menu"; it's read the same way."""
	saved = config.server_settings()
	raw = saved.get('school_menus')
	if not isinstance(raw, list):
		raw = [saved.get('school_menu')]
	return [_school(x) for x in raw if isinstance(x, dict) and x.get('school')]


def _school(raw: dict) -> dict:
	meals = raw.get('meals') if isinstance(raw.get('meals'), dict) else {}
	show = raw.get('show_types')
	service = raw.get('service') if raw.get('service') in SERVICES else 'mealviewer'
	users = raw.get('users') if isinstance(raw.get('users'), list) else []
	users = [int(u) for u in users if str(u).lstrip('-').isdigit()]
	off = raw.get('users_off') if isinstance(raw.get('users_off'), list) else []
	return {'service': service, 'school': str(raw['school']), 'building': raw.get('building') or None,
		'meals': {str(k): int(v) for k, v in meals.items() if v},
		'show_types': [str(t).upper() for t in show] if isinstance(show, list) else None,
		'source': raw.get('source') if isinstance(raw.get('source'), dict) else None,
		'users': users,
		# Those of them who don't have the school's meals unless someone tags them: they usually bring their own
		'users_off': [int(u) for u in off if str(u).lstrip('-').isdigit() and int(u) in users]}


def settings(config) -> dict | None:
	"""The first school (schools()), or None when there's none."""
	return next(iter(schools(config)), None)


def services() -> list[dict]:
	"""The menu services there are, for the admin page: [{"id", "label", "typed", "building"}]."""
	return [{'id': k, 'label': v['label'], 'typed': v['typed'], 'building': k == 'schoolcafe'} for k, v in SERVICES.items()]


def resolve(service: str, school: str, building: str | None = None) -> dict:
	"""What a source needs to read a school's menu, from what the admin gave: {"school", "name", ...ids}.
	MealViewer needs nothing but the name."""
	if service not in SERVICES:
		raise GrocyError('Choose the menu service the school uses')
	if service == 'mealviewer':
		name = school_from(school)
		return {'school': name, 'name': name}
	return SERVICES[service]['resolve'](school, building)


def read(s: dict, start: dt.date, end: dt.date, fetcher=None, blocks=None) -> tuple[str, dict]:
	"""(the school's name, its menu from start to end) with these settings ({"service", "school", "source"})."""
	if s.get('service', 'mealviewer') == 'mealviewer':
		return parse((fetcher or fetch)(s['school'], start, end))
	src = s.get('source') or resolve(s['service'], s['school'], s.get('building'))
	return SERVICES[s['service']]['read'](src, start, end, blocks)


def status(config) -> dict | None:
	raw = config.server_settings().get('school_menu_status')
	return raw if isinstance(raw, dict) else None


def school_from(text: str) -> str:
	"""The school's MealViewer name, from the name itself or its page's address."""
	text = (text or '').strip().rstrip('/')
	if '/' in text:
		text = text.split('?', 1)[0].split('#', 1)[0].rstrip('/').rsplit('/', 1)[-1]
	if not SCHOOL_NAME.match(text):
		raise GrocyError('Give the school as MealViewer names it, e.g. ExampleElementary, or its page’s address, '
			'e.g. https://schools.mealviewer.com/school/ExampleElementary')
	return text


def clean_all(db: Database, body: dict, config=None) -> list[dict]:
	"""The schools from the admin page, {"schools": [...]} (or one school, as before 0.8.8), each checked
	(clean()). Each meal gets one school's menu; schools left empty are dropped."""
	raw = body.get('schools') if 'schools' in body else [body]
	if not isinstance(raw, list) or len(raw) > 20:
		raise GrocyError('schools: a list of schools')
	out, taken = [], {}
	known = schools(config) if config is not None else []
	for one in raw:
		s = clean(db, one if isinstance(one, dict) else {}, known)
		if s is None:
			continue
		for block, section in s['meals'].items():
			if section in taken:
				name = db.scalar('SELECT name FROM meal_plan_sections WHERE id = ?', [section])
				raise GrocyError(f"{name} already gets {taken[section]}'s menu: give each school its own meals")
			taken[section] = s['school']
		out.append(s)
	return out


def clean(db: Database, body: dict, known: list[dict] | None = None) -> dict | None:
	"""One school from the admin page, checked, with the source's ids looked up: not again for a school
	already saved (known), as it was. An empty school is None."""
	if not str(body.get('school') or '').strip():
		return None
	service = str(body.get('service') or 'mealviewer')
	if service not in SERVICES:
		raise GrocyError('Choose the menu service the school uses')
	building = str(body.get('building') or '').strip() or None
	meals = {}
	for block, section in (body.get('meals') or {}).items():
		if section in (None, '', 0):
			continue
		try:
			section = int(section)
		except (TypeError, ValueError):
			raise GrocyError(f'{block}: not a meal')
		if not db.scalar('SELECT 1 FROM meal_plan_sections WHERE id = ?', [section]):
			raise GrocyError(f'{block}: that meal does not exist')
		meals[str(block).strip().title()] = section
	if not meals:
		raise GrocyError('Choose the meal the school lunch goes in, e.g. Kids Lunch')
	same = next((k for k in known or [] if k['service'] == service and k['school'] == str(body['school']).strip()
		and (k.get('building') or None) == building), None)
	src = (same.get('source') or {'school': same['school']}) if same else resolve(service, str(body['school']), building)
	out = {'service': service, 'school': src['school'], 'meals': meals}
	if service != 'mealviewer':
		out['source'] = src
		if src.get('building'):
			out['building'] = src['building']
	show = body.get('show_types')
	if show is not None:
		if not isinstance(show, list) or len(show) > 100:
			raise GrocyError('show_types: a list of item types')
		out['show_types'] = sorted({str(t).strip().upper() for t in show if str(t).strip()})
	users = body.get('users') or []
	if not isinstance(users, list) or any(isinstance(u, bool) or not isinstance(u, int) for u in users):
		raise GrocyError('users: a list of user ids')
	for u in users:
		if not db.scalar('SELECT 1 FROM users WHERE id = ?', [u]):
			raise GrocyError(f'users: there is no user {u}')
	out['users'] = sorted(set(users))
	# Who doesn't have the school's meals by default (sabourinj/Basil#25): some of its users
	off = body.get('users_off') or []
	if not isinstance(off, list) or any(isinstance(u, bool) or not isinstance(u, int) for u in off):
		raise GrocyError('users_off: a list of user ids')
	if any(u not in out['users'] for u in off):
		raise GrocyError("users_off: only the school's own users")
	out['users_off'] = sorted(set(off))
	return out


# ------------------------------------------------------------------ MealViewer

def fetch(school: str, start: dt.date, end: dt.date) -> dict:
	"""MealViewer's answer for these days. Raises GrocyError saying what went wrong."""
	url = API.format(school=school, start=start.strftime('%m-%d-%Y'), end=end.strftime('%m-%d-%Y'))
	try:
		res = httpx.get(url, timeout=20, headers={'User-Agent': f'basil-server/{VERSION}', 'Accept': 'application/json'})
	except httpx.TimeoutException:
		raise GrocyError('MealViewer took too long to answer', 502)
	except httpx.HTTPError as ex:
		raise GrocyError(f"Couldn't reach MealViewer: {ex}", 502)
	if res.status_code == 404:
		raise GrocyError(f'MealViewer has no school called {school}', 400)
	if res.status_code >= 400:
		raise GrocyError(f'MealViewer answered {res.status_code}', 502)
	try:
		data = res.json()
	except ValueError:
		raise GrocyError('MealViewer sent something that isn’t a menu', 502)
	if not isinstance(data, dict) or not isinstance(data.get('physicalLocation'), dict):
		raise GrocyError(f'MealViewer has no school called {school}', 400)
	return data


def parse(data: dict) -> tuple[str, dict]:
	"""(the school's name, {"YYYY-MM-DD": {block name: [(item name, item type), ...]}})."""
	name = str((data.get('physicalLocation') or {}).get('name') or '')
	days: dict = {}
	for day in data.get('menuSchedules') or []:
		date = str(((day or {}).get('dateInformation') or {}).get('dateFull') or '')[:10]
		if not re.match(r'^\d{4}-\d{2}-\d{2}$', date):
			continue
		blocks = days.setdefault(date, {})
		for block in day.get('menuBlocks') or []:
			items = blocks.setdefault(str(block.get('blockName') or '').strip().title(), [])
			for line in ((block.get('cafeteriaLineList') or {}).get('data') or []):
				for item in ((line or {}).get('foodItemList') or {}).get('data') or []:
					item_name = str((item or {}).get('item_Name') or '').strip()
					if item_name:
						items.append((item_name, str(item.get('item_Type') or '').strip().upper()))
	return name, days


def _is_side(item_type: str) -> bool:
	words = re.findall(r'[A-Z]+', item_type.upper())
	return any(w in SIDE_TYPES or w.rstrip('S') in SIDE_TYPES or w[:-3] + 'Y' in SIDE_TYPES and w.endswith('IES') for w in words)


# Sides by name, for a menu without item types: the last word, singular
SIDE_NAMES = {'CARROT', 'BEAN', 'BROCCOLI', 'CORN', 'PEA', 'POTATO', 'TOMATO', 'SQUASH', 'SPINACH', 'CUCUMBER', 'CELERY',
	'APPLE', 'APPLESAUCE', 'PEAR', 'PEACH', 'ORANGE', 'BANANA', 'GRAPE', 'BERRY', 'MELON', 'PINEAPPLE', 'RAISIN', 'FRY',
	'TOT', 'CHIP', 'DIP', 'SALSA', 'KETCHUP', 'DRESSING', 'WATER', 'CUP'}


def _side_by_name(name: str) -> bool:
	"""For a menu without item types (a calendar): a side by its last word, e.g. "Chocolate Milk", "Glazed
	Carrots", "Mixed Veggies" (not "Veggie Burger")."""
	words = re.findall(r'[A-Za-z]+', name)
	if not words:
		return False
	w = words[-1].upper()
	one = w[:-3] + 'Y' if w.endswith('IES') else w[:-2] if w.endswith(('OES', 'HES')) else w.rstrip('S')
	return _is_side(w) or w in SIDE_NAMES or one in SIDE_NAMES


def _shown(item_type: str, show: list[str] | None) -> bool:
	return item_type in show if show is not None else not _is_side(item_type)


def main_dishes(items: list[tuple[str, str]], show: list[str] | None = None) -> str | None:
	"""A day's note: its items of the types shown (by default, the mains, without the sides). None for a
	day off."""
	real = [(n, t) for n, t in items if t != 'MISCELLANEOUS']
	if not real:
		return None
	mains = [n for n, t in real if (_shown(t, show) if t else not _side_by_name(n))] or [real[0][0]]
	seen, names = set(), []
	for n in mains:
		if n.lower() not in seen:
			seen.add(n.lower())
			names.append(n)
	text = ' / '.join(names[:MAX_MAINS])
	if len(names) > MAX_MAINS:
		text += f' + {len(names) - MAX_MAINS} more'
	return text


def types(menu: dict, blocks: list[str] | None = None, show: list[str] | None = None) -> list[dict]:
	"""The item types a menu uses ({day: {block: items}}, from parse()), in the blocks given (all of them
	without), most used first: [{"type", "examples": [up to 3 item names], "items", "side", "shown"}].
	Days off's MISCELLANEOUS isn't one: it's never shown."""
	found: dict = {}
	for day in menu.values():
		for block, items in day.items():
			if blocks is not None and block not in blocks:
				continue
			for name, t in items:
				if t == 'MISCELLANEOUS':
					continue
				f = found.setdefault(t, {'type': t, 'examples': [], 'items': 0})
				f['items'] += 1
				if name not in f['examples'] and len(f['examples']) < 3:
					f['examples'].append(name)
	out = sorted(found.values(), key=lambda f: (-f['items'], f['type']))
	for f in out:
		f['side'] = _is_side(f['type'])
		f['shown'] = _shown(f['type'], show)
	return out


def read_types(s: dict, blocks: list[str] | None, show: list[str] | None, fetcher=None,
		today: dt.date | None = None) -> dict:
	"""What types() finds in a school's next four weeks ({"service", "school", "source"} as in settings()),
	with the school's name. A source without item types (a calendar) has none to choose."""
	today = today or _today()
	service = s.get('service', 'mealviewer')
	name, menu = read(s, today, today + dt.timedelta(days=27), fetcher, blocks)
	typed = service == 'mealviewer' or SERVICES[service]['typed']
	return {'service': service, 'school': s['school'], 'school_name': name or s['school'], 'typed': typed,
		'types': types(menu, blocks, show) if typed else []}


# ------------------------------------------------------------------ the meal plan

def apply(db: Database, menu: dict, meals: dict, today: dt.date, show: list[str] | None = None) -> dict:
	"""Brings the meal plan in line with the menu ({day: {block: items}}, from parse()). Returns counts."""
	out = {'added': 0, 'updated': 0, 'removed': 0, 'school_days': 0}
	sections = {r['id'] for r in db.query('SELECT id FROM meal_plan_sections')}
	school_days = set()
	for day, blocks in sorted(menu.items()):
		if day < today.isoformat():
			continue
		for block, section in meals.items():
			if section not in sections or block not in blocks:
				continue
			note = main_dishes(blocks[block], show)
			if note:
				school_days.add(day)
			mine = db.one('SELECT * FROM basil_school_menus WHERE day = ? AND section_id = ?', [day, section])
			if mine and mine['hidden']:
				# Hidden for the day: kept up to date in case it's shown again
				if (note or '') != mine['note']:
					db.execute('UPDATE basil_school_menus SET note = ? WHERE day = ? AND section_id = ?', [note or '', day, section])
				continue
			entry = db.get('meal_plan', mine['meal_plan_id']) if mine and mine['meal_plan_id'] else None
			ours = entry is not None and str(entry['day'])[:10] == day and entry.get('section_id') == section \
				and entry.get('type') == 'note' and (entry.get('note') or '') == mine['note']
			if mine and mine['meal_plan_id'] and not ours:
				# Deleted some other way: hidden. Edited: theirs now. Neither is added back.
				db.execute('UPDATE basil_school_menus SET meal_plan_id = NULL, hidden = ? WHERE day = ? AND section_id = ?',
					[1 if entry is None else 0, day, section])
				continue
			if not note:
				if ours:
					db.delete('meal_plan', entry['id'])
					db.execute('DELETE FROM basil_school_menus WHERE day = ? AND section_id = ?', [day, section])
					out['removed'] += 1
				continue
			if ours:
				if entry['note'] != note:
					db.update('meal_plan', entry['id'], {'note': note})
					db.execute('UPDATE basil_school_menus SET note = ? WHERE day = ? AND section_id = ?', [note, day, section])
					out['updated'] += 1
				continue
			if mine:
				continue  # a person took it over or deleted it
			if db.scalar('SELECT 1 FROM meal_plan WHERE day = ? AND section_id = ?', [day, section]):
				continue  # something's planned there already
			entry_id = db.insert('meal_plan', {'day': day, 'type': 'note', 'note': note, 'section_id': section})
			db.insert('basil_school_menus', {'day': day, 'section_id': section, 'meal_plan_id': entry_id, 'note': note})
			out['added'] += 1
	out['school_days'] = len(school_days)
	return out


# What a school meal keeps as the school set it: its day and its meal
FIXED = ('day', 'section_id')


def _ids(db: Database) -> set:
	return {r['meal_plan_id'] for r in db.query('SELECT meal_plan_id FROM basil_school_menus WHERE meal_plan_id IS NOT NULL')}


def mark(db: Database, rows: list[dict], now_at: dt.datetime | None = None, config=None):
	"""Adds "basil_school": true or false to each meal_plan row, and to a school meal "basil_school_kids":
	its school's users, [{"id", "name", "on"}], on for the ones having it. Marks a school meal done once
	it's been eaten (settle)."""
	ids = _ids(db) if rows else set()
	for row in rows:
		row['basil_school'] = row.get('id') in ids
	mine = [r for r in rows if r['basil_school']]
	if mine:
		_kids(db, mine, config)
	settle(db, mine, now_at)


def _school_by_section(config) -> dict:
	"""{section id: (the school's user ids, the set of them having its meals unless untagged)}."""
	out = {}
	for s in (schools(config) if config is not None else []):
		default = set(s['users']) - set(s.get('users_off') or [])
		for section in s['meals'].values():
			out[section] = (s['users'], default)
	return out


def _kids(db: Database, rows: list[dict], config):
	by_section = _school_by_section(config)
	# People only: a service account (a device, migration 9026) never has a school meal
	names = {u['id']: (u['first_name'] or '').strip() or u['username']
		for u in db.query('SELECT id, username, first_name FROM users WHERE service = 0')}
	saved = {r['meal_plan_id']: r['users'] for r in db.query(
		'SELECT meal_plan_id, users FROM basil_school_menus WHERE meal_plan_id IN (%s)' % ','.join('?' * len(rows)),
		[r['id'] for r in rows])}
	for row in rows:
		users, default = by_section.get(row.get('section_id'), ([], set()))
		school = [u for u in users if u in names]
		having = _having(saved.get(row['id']), school, default)
		row['basil_school_kids'] = [{'id': u, 'name': names[u], 'on': u in having} for u in school]


def _having(saved: str | None, school: list[int], default: set) -> set:
	"""Who has a school meal: as tagged on it, else the school's default (its users but users_off)."""
	if saved is None:
		return default & set(school)
	try:
		return {int(u) for u in json.loads(saved)}
	except (ValueError, TypeError):
		return default & set(school)


def keep_past_kids(db: Database, config):
	"""Before the schools' settings change: a done school meal that follows its school's default (users NULL)
	is given who had it by that default, so a new default, or new users, don't rewrite who had it."""
	by_section = _school_by_section(config)
	rows = db.query('''SELECT m.id, m.section_id, m.day, m.done FROM basil_school_menus s
		JOIN meal_plan m ON m.id = s.meal_plan_id WHERE s.users IS NULL''')
	if not rows:
		return
	settle(db, rows)
	for row in rows:
		if _done(row):
			_, default = by_section.get(row.get('section_id'), ([], set()))
			db.execute('UPDATE basil_school_menus SET users = ? WHERE meal_plan_id = ?', [json.dumps(sorted(default)), row['id']])


def set_kids(db: Database, config, entry_id: int, kids: list[int]) -> list[dict]:
	"""Who's having a school meal: some of its school's users. Returns its "basil_school_kids"."""
	row = db.one('SELECT * FROM meal_plan WHERE id = ?', [entry_id])
	if row is None or not is_school(db, entry_id):
		raise NotFound('No school meal has that id')
	# Once the meal is done (its time has passed), who had it is settled
	settle(db, [row])
	if _done(row):
		raise GrocyError("That meal is done, so who had it can't change")
	school, default = _school_by_section(config).get(row.get('section_id'), ([], set()))
	if any(k not in school for k in kids):
		raise GrocyError("Only the school's own users can have its meals")
	# The default isn't kept, so the meal follows it should the default change
	value = None if set(kids) == default else json.dumps(sorted(set(kids)))
	db.execute('UPDATE basil_school_menus SET users = ? WHERE meal_plan_id = ?', [value, entry_id])
	mark(db, [row], config=config)
	return row['basil_school_kids']


MEAL_TIME = re.compile(r'(\d{1,2})(?::(\d{2}))?\s*([ap])?\.?m?\b', re.I)


def _minutes(text) -> int | None:
	"""Minutes after midnight of a meal section's time, e.g. "12:00" or "7 AM" (as the apps read it)."""
	m = MEAL_TIME.search(str(text or ''))
	if not m or (m.group(2) is None and not m.group(3)):
		return None
	h, mins, ap = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or '').lower()
	if ap == 'p' and h < 12:
		h += 12
	if ap == 'a' and h == 12:
		h = 0
	return h * 60 + mins if h <= 23 and mins <= 59 else None


def settle(db: Database, rows: list[dict], now_at: dt.datetime | None = None):
	"""A school meal is eaten at school, so nobody marks it done: it's done once its meal's time has passed,
	or once its day is over when the meal has no time. Changes rows and the database."""
	due = [r for r in rows if not _done(r)]
	if not due:
		return
	now_at = now_at or _now()
	today, minute = now_at.date().isoformat(), now_at.hour * 60 + now_at.minute
	times = {r['id']: _minutes(r['time_info']) for r in db.query('SELECT id, time_info FROM meal_plan_sections')}
	done = []
	for row in due:
		day = str(row.get('day') or '')[:10]
		at = times.get(row.get('section_id'))
		if day < today or (day == today and at is not None and at <= minute):
			row['done'] = 1
			done.append(row['id'])
	if done:
		db.execute(f'UPDATE meal_plan SET done = 1 WHERE id IN ({",".join("?" * len(done))})', done)


def _done(row: dict) -> bool:
	try:
		return int(row.get('done') or 0) == 1
	except (TypeError, ValueError):
		return False


def is_school(db: Database, entry_id) -> bool:
	return db.scalar('SELECT 1 FROM basil_school_menus WHERE meal_plan_id = ?', [entry_id]) is not None


def check_edit(db: Database, current: dict, body: dict):
	"""Refuses to move a school meal to another day or meal (409): the school sets those."""
	if not is_school(db, current['id']):
		return
	for key in FIXED:
		if key in body and str(body[key] or '')[:10] != str(current.get(key) or '')[:10]:
			raise GrocyError("A school meal stays on the school's day; hide it for the day instead", 409)


def hide(db: Database, entry_id):
	"""A school meal's entry is being deleted: it's hidden for that day, and not added back."""
	db.execute('UPDATE basil_school_menus SET meal_plan_id = NULL, hidden = 1 WHERE meal_plan_id = ?', [entry_id])


def hidden(db: Database, start: str | None = None, end: str | None = None) -> list[dict]:
	"""The school meals hidden from start (default today) to end, but not days that became days off."""
	start = start or _today().isoformat()
	args = [start] + ([end] if end else [])
	return db.query('SELECT day, section_id, note FROM basil_school_menus WHERE hidden = 1 AND note != \'\' AND day >= ?'
		+ (' AND day <= ?' if end else '') + ' ORDER BY day, section_id', args)


def show(db: Database, day: str, section_id: int) -> int:
	"""Puts a hidden school meal back in the plan, beside whatever else is there. Returns its entry's id."""
	row = db.one('SELECT * FROM basil_school_menus WHERE day = ? AND section_id = ? AND hidden = 1 AND note != \'\'',
		[day, section_id])
	if row is None:
		raise NotFound('No school meal is hidden there')
	entry_id = db.insert('meal_plan', {'day': day, 'type': 'note', 'note': row['note'], 'section_id': section_id})
	db.execute('UPDATE basil_school_menus SET meal_plan_id = ?, hidden = 0 WHERE day = ? AND section_id = ?',
		[entry_id, day, section_id])
	return entry_id


def sync(config, fetcher=None, today: dt.date | None = None) -> dict:
	"""One sync of every school. Returns what changed, the first school's name and the sums, with each
	school's own in "schools", and keeps it as the status. A school whose menu can't be read is skipped,
	and said so; when none can be, raises GrocyError (also kept)."""
	all_schools = schools(config)
	if not all_schools:
		raise GrocyError('No school is set')
	today = today or _today()
	with _lock:
		each, errors = [], []
		for s in all_schools:
			try:
				name, menu = read(s, today, today + dt.timedelta(days=DAYS - 1), fetcher, list(s['meals']))
				db = Database(config.db_path)
				db.origin = lambda: (None, VIA)  # Activity: added by the schedule, not a person
				try:
					with db.transaction():
						counts = apply(db, menu, s['meals'], today, s['show_types'])
				finally:
					db.close()
				each.append({'service': s['service'], 'school': s['school'], 'school_name': name or s['school'], 'ok': True,
					**counts})
			except GrocyError as ex:
				errors.append(ex)
				each.append({'service': s['service'], 'school': s['school'], 'school_name': s['school'], 'ok': False,
					'message': ex.message})
		if len(errors) == len(all_schools):
			message = errors[0].message if len(errors) == 1 else '; '.join(f"{e['school']}: {e['message']}" for e in each)
			config.save_server_settings({'school_menu_status': {'at': now(), 'ok': False, 'message': message, 'schools': each}})
			raise GrocyError(message, errors[0].status) if len(errors) > 1 else errors[0]
		first = next(e for e in each if e['ok'])
		result = {'service': first['service'], 'school': first['school'], 'school_name': first['school_name'],
			**{k: sum(e.get(k, 0) for e in each) for k in ('added', 'updated', 'removed', 'school_days')}}
		if len(all_schools) > 1:
			result['schools'] = each
		failed = [e for e in each if not e['ok']]
		config.save_server_settings({'school_menu_status': {'at': now(), 'ok': not failed, **result,
			**({'message': '; '.join(f"{e['school']}: {e['message']}" for e in failed)} if failed else {})}})
		return result


# ------------------------------------------------------------------ in the background

def _run(config):
	if _wake.wait(FIRST_AFTER_SECONDS):
		_wake.clear()
	while True:
		if schools(config):
			try:
				r = sync(config)
				log.info('School menu: %d added, %d changed, %d removed', r['added'], r['updated'], r['removed'])
			except GrocyError as ex:
				log.warning('School menu: %s', ex.message)
			except Exception:  # noqa: BLE001 - keep the thread going
				log.exception('School menu sync failed')
		_wake.wait(EVERY_SECONDS)
		_wake.clear()


def start(config):
	"""Syncs every 6 hours, in a thread of its own. The server calls this once it's serving."""
	global _thread
	if _thread is None:
		_thread = threading.Thread(target=_run, args=(config,), name='school-menu', daemon=True)
		_thread.start()


def wake():
	"""Sync soon, e.g. after the settings change (only once start() has run)."""
	_wake.set()
