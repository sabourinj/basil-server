"""Where a school's menu comes from, besides MealViewer (services/school_menus.py has MealViewer and does the
rest). Each source turns what the admin gives (a menu page's address, a district and school) into the ids
its API wants, once, when the settings are saved (resolve()), and then reads a span of days (read()).

Every source reads into the same shape: {"YYYY-MM-DD": {"Breakfast" | "Lunch": [(item name, ITEM TYPE)]}}.
A day off is a day with an empty list; a day the source says nothing about isn't there at all, so the
meal plan isn't touched for it. Item types are the district's own (upper-cased), e.g. ENTREE or VEGGIES,
for the admin to tick which show; a source without them (a calendar) gives "" for every item.

* Nutrislice (<district>.nutrislice.com): a public JSON API, no key. The admin gives the school's menu page,
  https://<district>.nutrislice.com/menu/<school>[/<menu type>]; the district's school list says the
  school's name and its menu types, and those with "breakfast" or "lunch" in their name are its breakfast
  and lunch. A week's menu is /menu/api/weeks/school/<school>/menu-type/<type>/<Y>/<M>/<D>/ (the Sunday
  to Saturday week holding that day). Items come in order under section titles ("Entree", "Veggies"):
  those are the item types. A holiday is one item with is_holiday. A week not published yet (over a
  break) answers 404, and is skipped.
* SchoolCafé (www.schoolcafe.com, Cybersoft's): a public JSON API at webapis.schoolcafe.com, no key. The
  admin gives the district's page (www.schoolcafe.com/<district>) or its short name, and the school's name.
  Each meal (Breakfast, Lunch) has its own serving line, which differs by district; the first one is
  used, and the meals are those served in the last two months or the next three (a school on a break has
  none ahead). A week's menu is {"M/D/YYYY": {category: [items]}}. A day with nothing, {}, is a holiday or
  a week not published yet, which look the same, so it's left alone rather than taken for a day off; a
  day may also have placeholder items dated year 1.
* Health-e Pro (menus.healthepro.com): a public JSON API, no key. The admin gives the menu's page,
  .../organizations/<org>/sites/<site>/menus/<menu>; the site's other menus are its breakfast or lunch by
  name (or meal_type_id: 1 breakfast, 2 lunch). A month at a time comes as rows whose "setting" is JSON in a
  string: current_display, in weight order, is category headers ("Lunch Entree") and the recipes under
  them; days_off says a day off; daily_meal_items are what's served every day (milk), left out. A month
  not published yet answers 400.
* A calendar (.ics) link, which many districts publish (often a Google Calendar): one event a day, its
  dishes on the description's lines (or in the title, when that isn't just the calendar's name). Header
  lines ("Choice of Entrée", "On the side"), "or" and emoji are dropped; "No School" is a day off. It
  has no item types, so everything shows.

LINQ Connect isn't here: its API turns away anything that doesn't say it's a web browser.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re

import httpx

from ..config import VERSION
from ..errors import GrocyError

BLOCKS = ('Breakfast', 'Lunch')


def block_of(name: str) -> str | None:
	"""Breakfast or Lunch, from a menu's name ("K-8 Lunch", "Hot Breakfast"); None for neither."""
	n = (name or '').lower()
	if 'breakfast' in n:
		return 'Breakfast'
	if 'lunch' in n:
		return 'Lunch'
	return None


# ------------------------------------------------------------------ fetching

def http_get(url: str, params: dict | None = None) -> httpx.Response:
	"""The one place these sources reach out (tests replace it)."""
	return httpx.get(url, params=params, timeout=20, follow_redirects=True,
		headers={'User-Agent': f'basil-server/{VERSION}', 'Accept': 'application/json, text/calendar, */*'})


def _get(service: str, url: str, params: dict | None = None, missing: str | None = None) -> httpx.Response:
	try:
		res = http_get(url, params)
	except httpx.TimeoutException:
		raise GrocyError(f'{service} took too long to answer', 502)
	except httpx.HTTPError as ex:
		raise GrocyError(f"Couldn't reach {service}: {ex}", 502)
	if res.status_code == 404 and missing:
		raise GrocyError(missing, 400)
	if res.status_code >= 400:
		raise GrocyError(f'{service} answered {res.status_code}', 502)
	return res


def _json(service: str, url: str, params: dict | None = None, missing: str | None = None):
	res = _get(service, url, params, missing)
	if res.status_code == 204 or not res.content:
		return None
	try:
		return res.json()
	except ValueError:
		raise GrocyError(f'{service} sent something that isn’t a menu', 502)


def _days(start: dt.date, end: dt.date, first_weekday: int):
	"""The first day of each week from start's to end's, a week starting on first_weekday (0 Monday, 6 Sunday)."""
	d = start - dt.timedelta(days=(start.weekday() - first_weekday) % 7)
	while d <= end:
		yield d
		d += dt.timedelta(days=7)


def _put(menu: dict, day: str, block: str, items: list):
	menu.setdefault(day, {}).setdefault(block, []).extend(items)


# ------------------------------------------------------------------ Nutrislice

NUTRISLICE_PAGE = re.compile(r'^(?:https?://)?([a-z0-9-]+)\.nutrislice\.com/menu/(?:(?:school|menu)/)?([a-z0-9-]+)(?:/([a-z0-9-]+))?', re.I)
NUTRISLICE_HINT = 'e.g. https://example.nutrislice.com/menu/example-elementary/lunch'


def nutrislice_resolve(text: str, building: str | None = None) -> dict:
	m = NUTRISLICE_PAGE.match((text or '').strip())
	if not m:
		raise GrocyError("Give the school's Nutrislice menu page, " + NUTRISLICE_HINT)
	district, slug, picked = m.group(1).lower(), m.group(2).lower(), (m.group(3) or '').lower()
	if district in ('www', 'api'):
		raise GrocyError("Give the school's own Nutrislice menu page, " + NUTRISLICE_HINT)
	schools = _json('Nutrislice', f'https://{district}.api.nutrislice.com/menu/api/schools/',
		missing=f'{district}.nutrislice.com isn’t a Nutrislice district')
	school = next((s for s in schools or [] if isinstance(s, dict) and str(s.get('slug') or '').lower() == slug), None)
	if school is None:
		raise GrocyError(f'{district}.nutrislice.com has no school {slug}: give the address of its menu page')
	kinds = [t for t in school.get('active_menu_types') or [] if isinstance(t, dict) and t.get('slug')]
	menus = {}
	if picked:
		kind = next((t for t in kinds if str(t['slug']).lower() == picked), None)
		menus[block_of(kind.get('name') or picked) if kind else block_of(picked) or 'Lunch'] = picked
		menus.pop(None, None)
		if not menus:
			menus['Lunch'] = picked
	for t in kinds:
		b = block_of(str(t.get('name') or t['slug']))
		if b and b not in menus:
			menus[b] = str(t['slug'])
	if not menus:
		raise GrocyError(f"{school.get('name') or slug} has no breakfast or lunch menu on Nutrislice now: give its lunch menu's page, "
			+ NUTRISLICE_HINT)
	return {'school': f'https://{district}.nutrislice.com/menu/{slug}' + (f'/{picked}' if picked else ''),
		'name': str(school.get('name') or slug), 'district': district, 'slug': slug, 'menus': menus}


def nutrislice_read(src: dict, start: dt.date, end: dt.date, blocks=None) -> tuple[str, dict]:
	menu: dict = {}
	for block, kind in src['menus'].items():
		if blocks is not None and block not in blocks:
			continue
		for week in _days(start, end, 6):
			try:
				data = _json('Nutrislice', f"https://{src['district']}.api.nutrislice.com/menu/api/weeks/school/{src['slug']}"
					f"/menu-type/{kind}/{week:%Y/%m/%d}/") or {}
			except GrocyError as ex:
				if '404' in ex.message:
					continue  # not published yet, e.g. over a break
				raise
			for day in data.get('days') or []:
				date = str((day or {}).get('date') or '')[:10]
				if not (start.isoformat() <= date <= end.isoformat()):
					continue
				items, off, section = [], False, ''
				for it in day.get('menu_items') or []:
					if not isinstance(it, dict):
						continue
					if it.get('is_holiday'):
						off = True
					elif it.get('is_section_title'):
						section = str(it.get('text') or '').strip().upper()
					else:
						food = it.get('food') or {}
						name = str(food.get('name') or '').strip()
						if name:
							items.append((name, section or str(food.get('food_category') or '').strip().upper()))
				if items or off:
					_put(menu, date, block, items)
	return src['name'], menu


# ------------------------------------------------------------------ SchoolCafé

SCHOOLCAFE_API = 'https://webapis.schoolcafe.com/api/'
SCHOOLCAFE_PAGE = re.compile(r'^(?:https?://)?(?:www\.)?schoolcafe\.com/([A-Za-z0-9_-]+)', re.I)
DISTRICT_NAME = re.compile(r'^[A-Za-z0-9_-]{2,60}$')


def _us(d: dt.date) -> str:
	return d.strftime('%m/%d/%Y')


def schoolcafe_resolve(text: str, building: str | None = None, today: dt.date | None = None) -> dict:
	text = (text or '').strip()
	m = SCHOOLCAFE_PAGE.match(text)
	short = m.group(1) if m else text
	if not DISTRICT_NAME.match(short):
		raise GrocyError("Give the district's SchoolCafé page, e.g. https://www.schoolcafe.com/EXAMPLEISD, or its short name")
	building = (building or '').strip()
	if not building:
		raise GrocyError('Give the school’s name too, as SchoolCafé lists it')
	found = _json('SchoolCafé', SCHOOLCAFE_API + 'GetISDByShortName', {'shortname': short}) or []
	if not found or not isinstance(found[0], dict) or not found[0].get('ISDId'):
		raise GrocyError(f'SchoolCafé has no district called {short}')
	district = found[0]['ISDId']
	schools = [s for s in _json('SchoolCafé', SCHOOLCAFE_API + 'GetSchoolsList', {'districtId': district}) or []
		if isinstance(s, dict) and s.get('SchoolId')]
	want = building.casefold()
	exact = [s for s in schools if str(s.get('SchoolName') or '').strip().casefold() == want]
	near = exact or [s for s in schools if want in str(s.get('SchoolName') or '').casefold()]
	if len(near) != 1:
		some = ', '.join(sorted(str(s.get('SchoolName') or '').strip().title() for s in (near or schools))[:6])
		raise GrocyError((f'More than one school in {short.upper()} matches “{building}”' if near
			else f'{short.upper()} has no school called “{building}”') + (f': {some}…' if some else ''))
	school = near[0]
	today = today or dt.date.today()
	span = {'schoolid': school['SchoolId'], 'startdate': _us(today - dt.timedelta(days=60)),
		'enddate': _us(today + dt.timedelta(days=90))}
	lines = {}
	for kind in _json('SchoolCafé', SCHOOLCAFE_API + 'GetMealType', span) or []:
		desc = str((kind or {}).get('MealTypeDescription') or '').strip()
		block = block_of(desc)
		if not block or block in lines:
			continue
		served = _json('SchoolCafé', SCHOOLCAFE_API + 'GetServiceLine', {**span, 'mealtype': desc}) or []
		line = next((str(x.get('ServingLineDescription')) for x in served if isinstance(x, dict) and x.get('ServingLineDescription')), None)
		if line:
			lines[block] = {'meal_type': desc, 'line': line}
	name = str(school.get('SchoolName') or building).strip().title()
	if not lines:
		raise GrocyError(f'{name} has no breakfast or lunch menu on SchoolCafé lately')
	return {'school': short.upper(), 'building': name, 'name': name, 'district_id': district,
		'school_id': school['SchoolId'], 'lines': lines}


def schoolcafe_read(src: dict, start: dt.date, end: dt.date, blocks=None) -> tuple[str, dict]:
	menu: dict = {}
	for block, served in src['lines'].items():
		if blocks is not None and block not in blocks:
			continue
		for monday in _days(start, end, 0):
			data = _json('SchoolCafé', SCHOOLCAFE_API + 'CalendarView/GetWeeklyMenuitems', {
				'SchoolId': src['school_id'], 'ServingDate': _us(monday), 'ServingLine': served['line'],
				'MealType': served['meal_type'], 'enabledWeekendMenus': 'false'}) or {}
			if not isinstance(data, dict):
				continue
			for key, kinds in data.items():
				try:
					date = dt.datetime.strptime(str(key)[:10], '%m/%d/%Y').date().isoformat()
				except ValueError:
					continue
				if not (start.isoformat() <= date <= end.isoformat()) or not isinstance(kinds, dict):
					continue
				if not kinds:
					continue  # a holiday, or not published yet: SchoolCafé doesn't say which
				items = []
				for kind, rows in kinds.items():
					rows = [r for r in rows or [] if isinstance(r, dict) and not str(r.get('ServingDate') or '').startswith('0001')]
					for r in sorted(rows, key=lambda r: r.get('DisplayOrder') or 0):
						name = str(r.get('MenuItemDescription') or '').strip()
						if name:
							items.append((name, str(r.get('Category') or kind).strip().upper()))
				if items:
					_put(menu, date, block, items)
	return src['name'], menu


# ------------------------------------------------------------------ Health-e Pro

HEALTHEPRO = 'https://menus.healthepro.com'
HEALTHEPRO_PAGE = re.compile(r'^(?:https?://)?menus\.healthepro\.com/organizations/(\d+)/sites/(\d+)(?:/menus/(\d+))?', re.I)
HEALTHEPRO_HINT = 'e.g. https://menus.healthepro.com/organizations/123/sites/456/menus/789'
HEALTHEPRO_TYPES = {1: 'Breakfast', 2: 'Lunch'}


def healthepro_resolve(text: str, building: str | None = None) -> dict:
	m = HEALTHEPRO_PAGE.match((text or '').strip())
	if not m:
		raise GrocyError("Give the school's Health-e Pro menu page, " + HEALTHEPRO_HINT)
	org, site, picked = int(m.group(1)), int(m.group(2)), int(m.group(3)) if m.group(3) else None
	listed = (_json('Health-e Pro', f'{HEALTHEPRO}/api/organizations/{org}/sites/{site}/menus/',
		missing='Health-e Pro has no such school') or {}).get('data') or []
	menus = {}

	def block(x):
		return block_of(str(x.get('name') or '')) or HEALTHEPRO_TYPES.get(x.get('meal_type_id'))
	for x in sorted((x for x in listed if isinstance(x, dict) and x.get('id')), key=lambda x: x['id'] != picked):
		b = block(x)
		if b and b not in menus:
			menus[b] = int(x['id'])
	if picked and picked not in menus.values():
		menus.setdefault('Lunch', picked)
	if not menus:
		raise GrocyError('That school has no breakfast or lunch menu on Health-e Pro: ' + HEALTHEPRO_HINT)
	sites = (_json('Health-e Pro', f'{HEALTHEPRO}/api/organizations/{org}/sites/list') or {}).get('data') or []
	name = next((str(x.get('name')) for x in sites if isinstance(x, dict) and x.get('id') == site and x.get('name')), f'Site {site}')
	return {'school': f'{HEALTHEPRO}/organizations/{org}/sites/{site}' + (f'/menus/{picked}' if picked else ''),
		'name': name, 'org': org, 'site': site, 'menus': menus}


def healthepro_read(src: dict, start: dt.date, end: dt.date, blocks=None) -> tuple[str, dict]:
	menu: dict = {}
	months = sorted({(d.year, d.month) for d in (start + dt.timedelta(days=i) for i in range((end - start).days + 1))})
	for block, menu_id in src['menus'].items():
		if blocks is not None and block not in blocks:
			continue
		for year, month in months:
			try:
				data = _json('Health-e Pro', f"{HEALTHEPRO}/api/organizations/{src['org']}/menus/{menu_id}/year/{year}/month/{month}/date_overwrites")
			except GrocyError as ex:
				if '400' in ex.message:
					continue  # not published yet
				raise
			for row in (data or {}).get('data') or []:
				date = str((row or {}).get('day') or '')[:10]
				if not (start.isoformat() <= date <= end.isoformat()):
					continue
				try:
					setting = json.loads(row.get('setting') or '{}')
				except (TypeError, ValueError):
					continue
				if isinstance(setting.get('days_off'), dict) and setting['days_off'].get('status'):
					_put(menu, date, block, [])
					continue
				daily = set(setting.get('daily_meal_items') or [])
				items, section = [], ''
				for x in sorted((x for x in setting.get('current_display') or [] if isinstance(x, dict)), key=lambda x: x.get('weight') or 0):
					if x.get('type') == 'category':
						section = str(x.get('name') or '').strip().upper()
					elif x.get('type') == 'recipe' and x.get('item') not in daily:
						name = str(x.get('name') or '').strip()
						if name:
							items.append((name, section))
				if items:
					_put(menu, date, block, items)
	return src['name'], menu


# ------------------------------------------------------------------ a calendar (.ics)

ICAL_HINT = 'e.g. https://example.org/lunch-menu.ics (webcal:// works too)'
# A title that only names the meal; the dishes are then in the description
MEAL_WORDS = re.compile(r'^\W*(?:(?:k-?\d+|elementary|middle|high|school|daily|hot|cold|menu|meals?)\s+)*'
	r'(?:breakfast|lunch|menu)(?:\s+menu)?\W*$', re.I)
TAG = re.compile(r'<[^>]+>')
# Lines that aren't dishes: headers, "or", and the like
NOT_A_DISH = re.compile(r'^(?:or|o|and|&|\+|choice of.*|choose.*|on the side.*|sides?|entr[eé]es?|main(?: dish)?|served with.*'
	r'|.*:|menu subject to change.*)$', re.I)
DAY_OFF = re.compile(r'\b(?:no school|no breakfast|no lunch|no meals?|school closed|holiday|vacation|recess|winter break'
	r'|spring break|teacher work ?day|professional development)\b', re.I)
# Emoji and other pictures (Unicode's symbol blocks and the variation selector)
PICTURES = re.compile('[\u2190-\u21ff\u2300-\u27bf\u2b00-\u2bff\ufe0f\u200d\U0001f000-\U0001faff]')


def _ical_url(text: str) -> str:
	url = (text or '').strip()
	if url.lower().startswith('webcal://'):
		url = 'https://' + url[9:]
	if not re.match(r'^https?://[^\s/]+\.[^\s/]+', url, re.I) or len(url) > 1000:
		raise GrocyError("Give the menu calendar's link, " + ICAL_HINT)
	return url


def _unfold(text: str) -> list[str]:
	lines: list[str] = []
	for raw in text.replace('\r\n', '\n').replace('\r', '\n').split('\n'):
		if raw[:1] in (' ', '\t') and lines:
			lines[-1] += raw[1:]
		else:
			lines.append(raw)
	return lines


def _unescape(value: str) -> str:
	value = re.sub(r'\\[nN]', '\n', value).replace('\\,', ',').replace('\\;', ';').replace('\\\\', '\\')
	value = re.sub(r'<br\s*/?>|</p>|</li>|</div>', '\n', value, flags=re.I)
	return html.unescape(TAG.sub('', value))


def parse_ical(text: str) -> tuple[str, list[dict]]:
	"""(the calendar's name, [{"date", "summary", "description"}]) of its all-day (or dated) events."""
	name, events, event = '', [], None
	for line in _unfold(text):
		key, _, value = line.partition(':')
		prop = key.split(';', 1)[0].upper()
		if prop == 'X-WR-CALNAME' and event is None:
			name = _unescape(value).strip()
		elif prop == 'BEGIN' and value.strip().upper() == 'VEVENT':
			event = {}
		elif prop == 'END' and value.strip().upper() == 'VEVENT':
			if event and event.get('date'):
				events.append(event)
			event = None
		elif event is not None:
			if prop == 'DTSTART':
				m = re.match(r'(\d{4})(\d{2})(\d{2})', value.strip())
				if m:
					event['date'] = f'{m.group(1)}-{m.group(2)}-{m.group(3)}'
			elif prop in ('SUMMARY', 'DESCRIPTION'):
				event[prop.lower()] = _unescape(value).strip()
	return name, events


def ical_items(summary: str, description: str, calendar: str = '') -> list[str] | None:
	"""An event's dishes: the description's lines (or, on one line, its parts between commas or bullets);
	the title itself when it's more than the meal's or calendar's name. None for a day off."""
	if DAY_OFF.search(summary or '') or DAY_OFF.search((description or '').split('\n', 2)[0] if description else ''):
		return None
	clean = lambda l: re.sub(r'\s+', ' ', PICTURES.sub('', l)).strip(' \t-•*·')
	lines = [clean(l) for l in (description or '').split('\n')]
	# A long line is a note (an allergy disclaimer), not a dish
	lines = [l for l in lines if l and len(l) <= 80 and not MEAL_WORDS.match(l) and not NOT_A_DISH.match(l)]
	# A dish wrapped onto the next line ("Saucy Chicken Chunks" / "w/Roll")
	joined: list[str] = []
	for l in lines:
		if joined and re.match(r'^(?:w/|with\b|&|\+|and\b|\()', l, re.I):
			joined[-1] += ' ' + l
		else:
			joined.append(l)
	lines = joined
	if len(lines) == 1:
		lines = [p.strip() for p in re.split(r'\s*(?:[,;|•·]|\s-\s)\s*', lines[0]) if p.strip()]
	if lines:
		return lines
	title = clean(summary or '')
	if title and not MEAL_WORDS.match(title) and title.casefold() != (calendar or '').casefold():
		return [p.strip() for p in re.split(r'\s*(?:[;|•·]|\s/\s)\s*', title) if p.strip()]
	return []


def ical_resolve(text: str, building: str | None = None) -> dict:
	url = _ical_url(text)
	body = _get('The calendar', url, missing='There’s no calendar at that link').text
	if 'BEGIN:VCALENDAR' not in body[:2000].upper():
		raise GrocyError('That link isn’t a calendar (.ics): ' + ICAL_HINT)
	name, _ = parse_ical(body)
	return {'school': url, 'name': name or re.sub(r'^https?://([^/]+).*$', r'\1', url), 'url': url}


def ical_read(src: dict, start: dt.date, end: dt.date, blocks=None) -> tuple[str, dict]:
	"""A day's events, each Breakfast or Lunch by its title (Lunch when it says neither)."""
	name, events = parse_ical(_get('The calendar', src['url'], missing='The menu calendar has gone from its link').text)
	menu: dict = {}
	for e in events:
		date = e['date']
		if not (start.isoformat() <= date <= end.isoformat()):
			continue
		block = block_of(e.get('summary') or '') or 'Lunch'
		if blocks is not None and block not in blocks:
			continue
		items = ical_items(e.get('summary') or '', e.get('description') or '', name)
		if items is None:
			_put(menu, date, block, [])  # no school
		elif items:
			_put(menu, date, block, [(i, '') for i in items])
	return name or src['name'], menu


# ------------------------------------------------------------------ the list

SOURCES = {
	'nutrislice': {'label': 'Nutrislice', 'resolve': nutrislice_resolve, 'read': nutrislice_read, 'typed': True},
	'schoolcafe': {'label': 'SchoolCafé', 'resolve': schoolcafe_resolve, 'read': schoolcafe_read, 'typed': True},
	'healthepro': {'label': 'Health-e Pro', 'resolve': healthepro_resolve, 'read': healthepro_read, 'typed': True},
	'ical': {'label': 'A calendar link (.ics)', 'resolve': ical_resolve, 'read': ical_read, 'typed': False},
}
