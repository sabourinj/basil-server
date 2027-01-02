"""Import from Grocy: copy everything from a running grocy server into basil-server, over grocy's API.

basil-server uses grocy's own schema, so rows are copied as they are, ids and all, and every
reference between them stays valid. The copy is built in a new database next to the live one;
only when it's complete are the old database and files moved to data/backups/ and the new ones
put in their place. A failure on the way leaves basil-server as it was.

What grocy's API can't give, and what happens instead:
  * API keys: grocy never lists them. basil-server's own keys are kept, so apps already
    connected to basil-server stay connected.
  * Passwords: grocy never reveals them. A user whose name already exists in basil-server keeps
    their basil-server password; anyone else needs one set on the admin page.
  * User settings: grocy only shows the settings of the user whose key is used.
  * basil-server's own per-user data (AI allowed, scan only, menu order) has no grocy counterpart:
    a user whose name already exists in basil-server keeps theirs.

Basil has no equipment or batteries: grocy's become custom entities, and batteries with a charge
interval chores, the way migration 9014 converts them (services/equipment_batteries.py).

Basil has no tasks either (migration 9019): grocy's tasks and task categories aren't copied, and the
notes say how many tasks were left behind. grocy's permissions for them go too, along with any other
grocy permission Basil doesn't have.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import logging
import os
import secrets
import shutil
import sqlite3
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx

from ..db import Database, migrate, quote_ident
from .files import VALID_NAME
from . import auto_add, equipment_batteries, grocy_tasks, meal_fields, module_access, product_review
from .users import UsersService, hash_password

log = logging.getLogger('basil_server')

# What /objects lists that are real tables, copied row for row. Views, and grocy's fixed
# permission list (the same in every install), are left out.
TABLES = (
	'quantity_units', 'locations', 'shopping_locations', 'product_groups', 'products',
	'quantity_unit_conversions', 'product_barcodes', 'stock', 'stock_log', 'shopping_lists', 'shopping_list',
	'recipes', 'recipes_pos', 'recipes_nestings', 'meal_plan_sections', 'meal_plan',
	'chores', 'chores_log', 'userfields', 'userentities', 'userobjects',
)
# Read from grocy but not copied: they become custom entities and chores (services/equipment_batteries.py)
CONVERTED = equipment_batteries.GROCY_TABLES
CONVERTED_FIELD_ENTITIES = ('equipment', 'batteries')
# Read from grocy only to say in the notes how many were left behind: Basil has no tasks (services/grocy_tasks.py)
LEFT_BEHIND = ('tasks',)
# grocy's custom fields on what Basil left behind, which aren't copied either
LEFT_BEHIND_FIELD_ENTITIES = grocy_tasks.GROCY_TABLES

# Emptied in the new database before the copy: the tables above, the ones filled separately,
# and grocy's caches, which are rebuilt from the copied data at the end
CLEARED = TABLES + (
	'users', 'user_permissions', 'basil_module_access', 'basil_user_preferences', 'basil_entity_views', 'basil_item_codes', 'basil_recipe_steps', 'basil_product_review', 'basil_activity_origin', 'user_settings', 'userfield_values', 'api_keys', 'sessions',
	'cache__quantity_unit_conversions_resolved', 'cache__products_average_price', 'cache__products_last_purchased',
	# After products, meal_plan and shopping_list, whose delete triggers fill the first (9036) and empty the others
	# (9041, 9042):
	# what Basil's own data remembered means nothing to grocy's
	'basil_removed_products', 'basil_leftover_meals', 'basil_purchase_list_items',
	# Grocy has no sharing: imported recipes start unshared, and links to the recipes the import replaced stop working
	'basil_recipe_shares',
	# Grocy's ingredients are all products': imported recipes have no text-only ones (9045)
	'basil_recipe_text_ingredients',
	# Grocy has no such data: nothing imported was shared with Open Food Facts, so every product is offered again
	'basil_off_contributions',
)

# grocy's cache tables and the views they're filled from (as in grocy's migrations 225 and 226)
CACHES = {
	'cache__quantity_unit_conversions_resolved': ('quantity_unit_conversions_resolved',
		'product_id, from_qu_id, from_qu_name, from_qu_name_plural, to_qu_id, to_qu_name, to_qu_name_plural, factor, path'),
	'cache__products_average_price': ('products_average_price', 'product_id, price'),
	'cache__products_last_purchased': ('products_last_purchased',
		'product_id, amount, best_before_date, purchased_date, price, location_id, shopping_location_id'),
}

# Files, by the column that names them (plain names) and grocy's file group
FILE_COLUMNS = (
	('products', 'picture_file_name', 'productpictures'),
	('recipes', 'picture_file_name', 'recipepictures'),
	('users', 'picture_file_name', 'userpictures'),
)
# Userfields of these types hold a base64-encoded name of a file in the userfiles group
FILE_USERFIELD_TYPES = ('file', 'image')

# The counts the admin page shows before and after
SUMMARY_TABLES = ('products', 'stock', 'locations', 'shopping_list', 'recipes', 'meal_plan', 'userfields')


class ImportFailed(Exception):
	pass


def clean_url(url: str | None) -> str:
	url = (url or '').strip().rstrip('/')
	if url.endswith('/api'):
		url = url[:-4]
	if not url.lower().startswith(('http://', 'https://')) or len(url) <= len('https://') or any(c.isspace() for c in url):
		raise ImportFailed("grocy's address must look like http://192.168.1.10:9283 or https://grocy.example.org")
	return url


class GrocySource:
	"""grocy's REST API, read-only."""

	def __init__(self, url: str, api_key: str, client: httpx.Client | None = None):
		self.url = clean_url(url)
		self.api_key = (api_key or '').strip()
		if not self.api_key:
			raise ImportFailed("Enter an API key from grocy (in grocy: Settings › Manage API keys)")
		self.headers = {'GROCY-API-KEY': self.api_key, 'Accept': 'application/json'}
		self._own_client = client is None
		self.http = client or httpx.Client(timeout=60, follow_redirects=True)

	def _request(self, path: str) -> httpx.Response:
		try:
			return self.http.get(self.url + '/api' + path, headers=self.headers)
		except httpx.HTTPError as ex:
			raise ImportFailed(f"Couldn't reach grocy at {self.url}: {ex}") from ex

	def get(self, path: str):
		res = self._request(path)
		if res.status_code == 401:
			raise ImportFailed('grocy refused the API key. Check that it was copied whole and has not expired.')
		if res.status_code >= 400:
			try:
				message = res.json().get('error_message')
			except ValueError:
				message = None
			raise ImportFailed(f'grocy answered {res.status_code} for {path}' + (f': {message}' if message else ''))
		try:
			return res.json()
		except ValueError as ex:
			raise ImportFailed(f"{self.url} answered {path} with something that isn't grocy's API. "
				"Is that grocy's address?") from ex

	def get_file(self, group: str, encoded_name: str) -> bytes | None:
		res = self._request(f'/files/{group}/{encoded_name}')
		return res.content if res.status_code == 200 else None

	def close(self):
		if self._own_client:
			self.http.close()


def _owner(source: GrocySource) -> dict:
	me = source.get('/user')
	me = me[0] if isinstance(me, list) and me else me
	if not isinstance(me, dict) or 'id' not in me:
		raise ImportFailed("grocy didn't say which user the API key belongs to")
	return me


def check(source: GrocySource, config) -> dict:
	"""What would be copied, without changing anything."""
	info = source.get('/system/info')
	version = (info.get('grocy_version') or {}).get('Version') if isinstance(info, dict) else None
	if not version:
		raise ImportFailed(f"{source.url} doesn't look like grocy: /api/system/info has no grocy version")
	owner = _owner(source)
	try:
		source.get(f"/users/{owner['id']}/permissions")
	except ImportFailed as ex:
		raise ImportFailed(f"The key belongs to {owner.get('username')}, who isn't an admin in grocy. Use an API "
			"key of a grocy admin, so users and their permissions can be copied too.") from ex

	counts = {t: len(source.get(f'/objects/{t}')) for t in SUMMARY_TABLES}
	counts['users'] = len(source.get('/users'))
	warnings = []
	if not version.startswith('4.'):
		warnings.append(f'This grocy is version {version}; basil-server follows grocy 4. Anything grocy {version} '
			"stores that grocy 4 doesn't is left out.")
	equipment, batteries = (len(source.get(f'/objects/{t}')) for t in ('equipment', 'batteries'))
	if equipment or batteries:
		with_interval = sum(1 for b in source.get('/objects/batteries') if int(b.get('charge_interval_days') or 0) > 0) if batteries else 0
		have = ' and '.join(x for x in (
			f"{equipment} piece{'s' if equipment != 1 else ''} of equipment" if equipment else '',
			f"{batteries} batter{'ies' if batteries != 1 else 'y'}" if batteries else '') if x)
		become = ' and '.join(x for x in (
			'the custom entity Equipment (with their manuals)' if equipment else '',
			'the custom entity Batteries' if batteries else '') if x)
		warnings.append(f"grocy has {have}, which Basil doesn't have: they'll become {become}"
			+ (f", and each of the {with_interval} batter{'ies' if with_interval != 1 else 'y'} with a charge interval "
				'gets a chore to charge it.' if with_interval else '.'))
	tasks = len(source.get('/objects/tasks'))
	if tasks:
		warnings.append(f"grocy has {tasks} task{'s' if tasks != 1 else ''}, which Basil doesn't have: "
			f"{'they' if tasks != 1 else 'it'} won't be copied. Add any you still need as chores.")
	remote_currency = _remote_config(source).get('CURRENCY')
	if remote_currency and remote_currency != config['CURRENCY']:
		warnings.append(f"grocy's currency is {remote_currency}; basil-server's is {config['CURRENCY']}. "
			'Prices are copied as numbers; change the currency setting if needed.')
	return {'url': source.url, 'grocy_version': version, 'user': owner.get('username'), 'counts': counts,
		'warnings': warnings}


def _remote_config(source: GrocySource) -> dict:
	try:
		value = source.get('/system/config')
		return value if isinstance(value, dict) else {}
	except ImportFailed:
		return {}


# ---------------------------------------------------------------------------------- the job

@dataclass
class Job:
	state: str = 'idle'  # idle, running, done, failed
	step: str = ''
	done: int = 0
	total: int = 0
	started: str | None = None
	finished: str | None = None
	error: str | None = None
	notes: list[str] = field(default_factory=list)
	summary: dict | None = None

	def progress(self, step: str, done: int = 0, total: int = 0):
		self.step, self.done, self.total = step, done, total

	def as_dict(self) -> dict:
		return asdict(self)


_job = Job()
_lock = threading.Lock()


def current_job() -> Job:
	return _job


def start(config, source: GrocySource, importer: dict) -> Job:
	"""Starts the copy in the background. Only one runs at a time."""
	global _job
	with _lock:
		if _job.state == 'running':
			raise ImportFailed('An import from grocy is already running')
		_job = Job(state='running', started=_now())
		job = _job
	threading.Thread(target=_run, args=(config, source, importer, job), name='grocy-import', daemon=True).start()
	return job


def _now() -> str:
	return dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _run(config, source: GrocySource, importer: dict, job: Job):
	try:
		job.summary = run(config, source, importer, job)
		job.state = 'done'
		job.progress('Done')
		log.warning('Imported from grocy at %s: %s', source.url, job.summary.get('counts'))
	except ImportFailed as ex:
		job.state, job.error = 'failed', str(ex)
	except Exception as ex:  # noqa: BLE001 - reported on the admin page rather than lost in a thread
		log.exception('Importing from grocy failed')
		job.state, job.error = 'failed', f'{ex.__class__.__name__}: {ex}'
	finally:
		job.finished = _now()
		source.close()


# ---------------------------------------------------------------------------------- reading

def _read(source: GrocySource, job: Job) -> dict:
	tables = TABLES + CONVERTED + LEFT_BEHIND
	steps = len(tables) + 4
	data: dict = {}
	for i, table in enumerate(tables):
		job.progress(f'Reading {table.replace("_", " ")}', i, steps)
		rows = source.get(f'/objects/{table}')
		if not isinstance(rows, list):
			raise ImportFailed(f'grocy sent something other than a list for {table}')
		data[table] = rows

	job.progress('Reading users and permissions', len(tables), steps)
	data['owner'] = _owner(source)
	data['users'] = source.get('/users')
	data['permissions'] = {u['id']: source.get(f"/users/{u['id']}/permissions") for u in data['users']}

	job.progress('Reading settings', len(tables) + 1, steps)
	data['user_settings'] = source.get('/user/settings')

	# Userentities' objects aren't listed with their userfields, so ask for each one
	job.progress('Reading custom entities', len(tables) + 2, steps)
	data['userentity_values'] = []
	entities_with_fields = {f['entity'] for f in data['userfields']}
	for ue in data['userentities']:
		entity = f"userentity-{ue['name']}"
		if entity not in entities_with_fields:
			continue
		for obj in data['userobjects']:
			if str(obj.get('userentity_id')) == str(ue['id']):
				values = source.get(f"/userfields/{entity}/{obj['id']}")
				data['userentity_values'].append((entity, obj['id'], values if isinstance(values, dict) else {}))
	return data


def _files(data: dict) -> list[tuple[str, str, str]]:
	"""(group, file name, base64 name) for every file the data refers to."""
	found = {}
	for table, column, group in FILE_COLUMNS:
		for row in data[table]:
			name = row.get(column)
			if name:
				found[(group, name)] = base64.b64encode(name.encode()).decode()

	file_fields = {(f['entity'], f['name']) for f in data['userfields'] if f.get('type') in FILE_USERFIELD_TYPES}
	if file_fields:
		def take(entity, values):
			for name, value in (values or {}).items():
				if value and (entity, name) in file_fields:
					# The stored name, before any "_" and the name to download it as
					decoded = meal_fields.userfile_name(value)
					if decoded:
						found[('userfiles', decoded)] = value
		for table in TABLES + CONVERTED + ('users',):
			for row in data[table]:
				take(table, row.get('userfields'))
		for entity, _, values in data['userentity_values']:
			take(entity, values)
	return [(group, name, encoded) for (group, name), encoded in found.items()]


def _download(source: GrocySource, files: list, storage: Path, job: Job, notes: list) -> int:
	saved = 0
	missing = []
	for i, (group, name, encoded) in enumerate(files):
		job.progress('Copying pictures and files', i, len(files))
		if not VALID_NAME.match(name) or '/' in name or '\\' in name:
			missing.append(name)
			continue
		content = source.get_file(group, encoded)
		if content is None:
			missing.append(name)
			continue
		folder = storage / group
		folder.mkdir(parents=True, exist_ok=True)
		(folder / name).write_bytes(content)
		saved += 1
	if missing:
		shown = ', '.join(missing[:5]) + (f' and {len(missing) - 5} more' if len(missing) > 5 else '')
		notes.append(f"{len(missing)} file(s) grocy refers to couldn't be copied (missing in grocy too?): {shown}")
	return saved


# ---------------------------------------------------------------------------------- writing

class _At:
	"""The config, pointed at another database file (for building the new one)."""

	def __init__(self, config, db_path: Path):
		self.data_dir = db_path.parent
		self.db_path = db_path
		self.storage_path = db_path.parent / 'storage'
		self._config = config

	def __getitem__(self, key):
		return self._config[key]


def _copy_rows(db: Database, table: str, rows: list, notes: list, extra: dict | None = None) -> int:
	columns = {c['name']: c for c in db.query(f'PRAGMA table_info({quote_ident(table)})')}
	ignored = set()
	for obj in rows:
		row = {}
		for key, value in obj.items():
			if key not in columns:
				if key not in ('userfields', 'display_name'):
					ignored.add(key)
				continue
			if isinstance(value, (dict, list)):
				value = json.dumps(value)
			elif value == '':
				value = None  # grocy reads empty strings back as NULL
			if value is None and columns[key]['notnull']:
				if columns[key]['dflt_value'] is not None:
					continue  # let the column's default apply
				# grocy's API reads '' back as null, so a null in a NOT NULL column was ''
				# (e.g. the name of the default meal plan section)
				value = ''
			row[key] = value
		if extra:
			row.update(extra(obj) if callable(extra) else extra)
		try:
			db.insert(table, row)
		except sqlite3.Error as ex:
			raise ImportFailed(f"Couldn't copy {table} row {obj.get('id')}: {ex}") from ex
	if ignored:
		notes.append(f"{table}: grocy has columns basil-server doesn't know ({', '.join(sorted(ignored))}); "
			'they were left out')
	return len(rows)


# basil-server's own columns (migrations 9003 and 9009) that grocy kept, if at all, in custom fields:
# column -> (table, field name, field caption, field types). The migrations match them the same way. A
# field counts when it's on that table and its name or caption matches (any case), the name winning.
NATIVE_FIELDS = {
	'brand': ('products', 'brand', 'brand', ('text-single-line', 'text-multi-line')),
	'leftover': ('products', 'leftover', 'leftover', ('checkbox',)),
	'do_not_buy': ('products', 'do_not_buy', 'do not buy', ('checkbox',)),
	'parent_product': ('products', 'parent_product', 'parent product', ('checkbox',)),
	'bulk': ('products', 'bulk', 'bulk', ('checkbox',)),
	'expiration_strategy': ('product_groups', 'expiration_strategy', 'expiration strategy', None),
	'auto_print_label': ('product_barcodes', 'auto_print_label', 'auto print label', ('checkbox',)),
	# A meal plan entry's (migration 9039, services/meal_fields.py)
	**{column: ('meal_plan', *rule) for column, rule in meal_fields.FIELDS.items()},
}
TRUE_VALUES = ('1', 'true', 'yes', 'on')
EXPIRATION_STRATEGIES = ('not_required', 'ai_estimate', 'user_entry')
TEXT_COLUMNS = ('brand',)


def native_field(userfields: list, column: str) -> str | None:
	"""The name of grocy's custom field that holds one of basil-server's own columns."""
	table, name, caption, types = NATIVE_FIELDS[column]
	candidates = [f for f in userfields if f.get('entity') == table and (types is None or f.get('type') in types)]
	for key, wanted in (('name', name), ('caption', caption)):
		for f in candidates:
			if str(f.get(key) or '').strip().lower() == wanted:
				return f['name']
	return None


def native_value(column: str, raw) -> object:
	"""A custom field's value as the column holds it, or None to leave the column's default."""
	if column in meal_fields.FIELDS:
		return meal_fields.column_value(column, raw)
	value = str(raw or '').strip()
	if column in TEXT_COLUMNS:
		return value or None
	if column == 'expiration_strategy':
		# A preset list keeps the chosen preset: Basil's key (ai_estimate) or its label (AI Estimate)
		value = value.lower().replace(' ', '_')
		return value if value in EXPIRATION_STRATEGIES else None
	return 1 if value.lower() in TRUE_VALUES else None


def _fill_native_fields(db: Database, data: dict, notes: list) -> int:
	"""Fills basil-server's own columns (migrations 9003, 9009 and 9039) from grocy's custom fields.

	grocy has none of these columns. The custom fields and their values are copied as well, so
	nothing grocy had is lost.
	"""
	filled = 0
	for column, (table, *_rest) in NATIVE_FIELDS.items():
		field = native_field(data['userfields'], column)
		if field is None:
			continue
		count = 0
		for row in data[table]:
			value = native_value(column, (row.get('userfields') or {}).get(field))
			if value is not None:
				db.execute(f'UPDATE {quote_ident(table)} SET {quote_ident(column)} = ? WHERE id = ?', [value, row['id']])
				count += 1
		if count:
			noun = {'products': ('product', 'products'), 'product_groups': ('product group', 'product groups'),
				'product_barcodes': ('barcode', 'barcodes'), 'meal_plan': ('meal plan entry', 'meal plan entries')}[table]
			notes.append(f"{column.replace('_', ' ').capitalize()}: {count} {noun[count != 1]} "
				f"set from grocy's custom field {field}, which was copied too.")
		filled += count
	return filled


def _convert_equipment_batteries(db: Database, data: dict, storage: Path, read_manual, notes: list) -> dict:
	"""grocy's equipment and batteries, as custom entities and chores (as migration 9014 does it)."""
	fields = [f for f in data['userfields'] if f.get('entity') in CONVERTED_FIELD_ENTITIES]
	values = {}
	for entity in CONVERTED_FIELD_ENTITIES:
		for row in data[entity]:
			if row.get('userfields'):
				values[(entity, str(row['id']))] = row['userfields']
	done = equipment_batteries.convert(db, storage, data['equipment'], data['batteries'],
		data['battery_charge_cycles'], fields, values, read_manual)
	if data['equipment']:
		notes.append(f"grocy's {len(data['equipment'])} piece(s) of equipment are now the custom entity Equipment, "
			'manuals included.')
	if data['batteries']:
		notes.append(f"grocy's {len(data['batteries'])} batteries are now the custom entity Batteries"
			+ (f", with a chore to charge each of the {done['chores']} that have a charge interval." if done['chores'] else '.'))
	if done['missing_manuals']:
		notes.append(f"{len(done['missing_manuals'])} equipment manual(s) couldn't be copied (missing in grocy too?): "
			+ ', '.join(done['missing_manuals'][:5]))
	return done


def _build(db: Database, config, data: dict, live: dict, importer: dict, notes: list,
		storage: Path | None = None, read_manual=None) -> dict:
	# grocy's triggers would add rows of their own while copying (inverse unit conversions,
	# meal plan recipes, ...), so they're set aside and put back afterwards
	triggers = db.query("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND sql IS NOT NULL")
	for t in triggers:
		db.execute(f"DROP TRIGGER {quote_ident(t['name'])}")
	for table in CLEARED:
		db.execute(f'DELETE FROM {quote_ident(table)}')
	db.execute(f"DELETE FROM sqlite_sequence WHERE name IN ({','.join('?' for _ in CLEARED)})", list(CLEARED))

	copied = dict(data)
	copied['userfields'] = [f for f in data['userfields']
		if f.get('entity') not in CONVERTED_FIELD_ENTITIES + LEFT_BEHIND_FIELD_ENTITIES]
	counts = {table: _copy_rows(db, table, copied[table], notes) for table in TABLES}
	product_review.backfill(db)  # the products' Recently added rows, which the set-aside trigger would have made
	if note := grocy_tasks.import_note(len(data.get('tasks') or [])):
		notes.append(note)
	converted = _convert_equipment_batteries(db, data, storage, read_manual or (lambda name: None), notes)
	counts['converted_objects'] = converted['objects']

	# Users: grocy's ids, and basil-server's password, AI permission, scan-only and service for a name
	# both have. grocy has none of ai_allowed, scan_only and service: anyone new gets the columns'
	# defaults (AI allowed, not scan-only, a person).
	hashes = {u['username']: u['password'] for u in live['users']}
	own = {u['username']: {k: u[k] for k in ('ai_allowed', 'scan_only', 'service') if k in u} for u in live['users']}
	unusable = hash_password(secrets.token_urlsafe(32))
	no_password = []

	def password(obj):
		basil_only = own.get(obj['username'], {})
		if obj['username'] in hashes:
			return {'password': hashes[obj['username']], **basil_only}
		no_password.append(obj['username'])
		return {'password': unusable, **basil_only}

	_copy_rows(db, 'users', data['users'], notes, extra=password)
	id_by_name = {u['username']: u['id'] for u in data['users']}

	# Whoever runs the import must still be able to sign in afterwards
	importer_name = importer['username']
	if importer_name not in id_by_name:
		id_by_name[importer_name] = db.insert('users', {
			'username': importer_name, 'first_name': importer.get('first_name'), 'last_name': importer.get('last_name'),
			'password': importer['password'],
		})
		notes.append(f"Your basil-server user {importer_name} isn't in grocy, so it was kept, as an admin.")
	importer_id = id_by_name[importer_name]

	# grocy's permission ids match basil-server's (both come from grocy's migration 0110), less the ones Basil
	# dropped with what they were for (equipment, batteries, tasks)
	known = {r['id'] for r in db.query('SELECT id FROM permission_hierarchy')}
	for user_id, rows in data['permissions'].items():
		for r in rows or []:
			if r.get('permission_id') in known:
				db.insert('user_permissions', {'user_id': user_id, 'permission_id': r['permission_id']})
	admin = db.scalar("SELECT id FROM permission_hierarchy WHERE name = 'ADMIN'")
	if not db.one('SELECT 1 FROM user_permissions WHERE user_id = ? AND permission_id = ?', [importer_id, admin]):
		db.insert('user_permissions', {'user_id': importer_id, 'permission_id': admin})
	# Each user's module levels from their grocy permissions (custom entities are copied by now)
	module_access.sync_all_from_grocy(db)

	no_password = [n for n in no_password if n != importer_name]
	if no_password:
		notes.append(f"Set a password on this page before these users can sign in: {', '.join(no_password)}. "
			"grocy doesn't reveal passwords.")

	# The key owner's settings (grocy shows no one else's)
	owner_id = data['owner']['id']
	settings = UsersService(db, config, owner_id)
	for key, value in (data['user_settings'] or {}).items():
		if value is None or key in grocy_tasks.SETTINGS or key in auto_add.GROCY_KEYS:
			continue
		settings.set_setting(key, json.dumps(value) if isinstance(value, (dict, list)) else value)

	# Adding products below their minimum to a shopping list: the key owner's grocy setting becomes the household's
	household = auto_add.from_grocy(data['user_settings'] or {})
	if household is not None:
		auto_add.save(config, *household)

	# Custom field values, kept against the copied fields' ids
	fields = {(f['entity'], f['name']): f['id'] for f in db.query('SELECT id, entity, name FROM userfields')}
	values = 0

	def put(entity, object_id, row_values):
		nonlocal values
		for name, value in (row_values or {}).items():
			field_id = fields.get((entity, name))
			if field_id is None or value in (None, ''):
				continue
			db.insert('userfield_values', {'field_id': field_id, 'object_id': str(object_id), 'value': value})
			values += 1

	for table in TABLES + ('users',):
		key = 'stock_id' if table == 'stock' else 'id'
		for row in data[table]:
			if row.get('userfields'):
				put(table, row.get(key), row['userfields'])
	for entity, object_id, row_values in data['userentity_values']:
		put(entity, object_id, row_values)
	counts['userfield_values'] = values
	counts['native_fields'] = _fill_native_fields(db, data, notes)

	# basil-server's own keys and sessions, moved to the user of the same name
	old_names = {u['id']: u['username'] for u in live['users']}
	for k in live['api_keys']:
		db.insert('api_keys', {**k, 'user_id': id_by_name.get(old_names.get(k['user_id']), importer_id)})
	for s in live['sessions']:
		user_id = id_by_name.get(old_names.get(s['user_id']))
		if user_id is not None:
			db.insert('sessions', {**s, 'user_id': user_id})
	counts['api_keys'] = len(live['api_keys'])
	# ...and its paired devices (grocy has none), whose keys were just kept with the same ids
	for d in live.get('basil_devices', []):
		db.insert('basil_devices', {**d, 'user_id': id_by_name.get(old_names.get(d['user_id']), importer_id)})
	counts['devices'] = len(live.get('basil_devices', []))
	# ...and each user's own preferences (grocy has none), for a name both have
	for p in live.get('basil_user_preferences', []):
		user_id = id_by_name.get(old_names.get(p['user_id']))
		if user_id is not None:
			db.insert('basil_user_preferences', {**p, 'user_id': user_id})
	# ...and their custom entities' views, for an entity both have by name (ids change in the copy)
	new_entity_ids = {r['name']: r['id'] for r in db.query('SELECT id, name FROM userentities')}
	for v in live.get('basil_entity_views', []):
		user_id = id_by_name.get(old_names.get(v['user_id']))
		entity_id = new_entity_ids.get(live.get('entity_names', {}).get(v['userentity_id']))
		if user_id is not None and entity_id is not None:
			db.insert('basil_entity_views', {**v, 'user_id': user_id, 'userentity_id': entity_id})
	counts['users'] = db.scalar('SELECT COUNT(*) FROM users')

	for t in triggers:
		db.execute(t['sql'])
	for cache, (view, columns) in CACHES.items():
		db.execute(f'INSERT INTO {cache} ({columns}) SELECT {columns} FROM {view}')
	return counts


def run(config, source: GrocySource, importer: dict, job: Job | None = None) -> dict:
	job = job or Job(state='running')
	notes = job.notes
	data = _read(source, job)

	staging = config.data_dir / 'grocy-import'
	shutil.rmtree(staging, ignore_errors=True)
	staging.mkdir(parents=True)
	try:
		files = _files(data)
		saved = _download(source, files, staging / 'storage', job, notes)

		def read_manual(name: str) -> bytes | None:
			job.progress('Copying equipment manuals')
			return source.get_file('equipmentmanuals', base64.b64encode(name.encode()).decode())

		job.progress('Building the new database')
		live_db = Database(config.db_path)
		try:
			live = {
				'users': live_db.query('SELECT * FROM users'),
				'api_keys': live_db.query('SELECT * FROM api_keys'),
				'sessions': live_db.query('SELECT * FROM sessions'),
				'basil_devices': live_db.query('SELECT * FROM basil_devices'),
				'basil_user_preferences': live_db.query('SELECT * FROM basil_user_preferences'),
				'basil_entity_views': live_db.query('SELECT * FROM basil_entity_views'),
				'entity_names': {r['id']: r['name'] for r in live_db.query('SELECT id, name FROM userentities')},
			}
		finally:
			live_db.close()

		new_path = staging / 'grocy.db'
		migrate(_At(config, new_path))
		db = Database(new_path)
		try:
			with db.transaction():
				counts = _build(db, config, data, live, importer, notes, staging / 'storage', read_manual)
			result = db.scalar('PRAGMA integrity_check')
			if result != 'ok':
				raise ImportFailed(f'The new database failed its integrity check: {result}')
			db.scalar('SELECT COUNT(*) FROM stock_current')  # the views grocy's API relies on still work
		finally:
			db.close()

		# Switch over: back up what's there, then move the new database and files in
		job.progress('Putting the new data in place')
		stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
		backup = config.data_dir / 'backups' / f'before-grocy-import-{stamp}'
		backup.mkdir(parents=True)
		src, dst = sqlite3.connect(config.db_path), sqlite3.connect(backup / 'grocy.db')
		try:
			src.backup(dst)
		finally:
			src.close()
			dst.close()
		os.replace(new_path, config.db_path)
		if config.storage_path.exists():
			shutil.move(str(config.storage_path), str(backup / 'storage'))
		new_storage = staging / 'storage'
		if new_storage.exists():
			shutil.move(str(new_storage), str(config.storage_path))
		else:
			config.storage_path.mkdir(parents=True, exist_ok=True)
	finally:
		shutil.rmtree(staging, ignore_errors=True)

	notes.append(f'Your earlier basil-server data was saved to {backup}.')
	if counts.get('api_keys'):
		notes.append("basil-server's API keys were kept, so apps already connected to it keep working. "
			"Apps that used grocy's keys need a key from this page.")
	if counts.get('devices'):
		notes.append(f"basil-server's {counts['devices']} paired device{'s' if counts['devices'] != 1 else ''} "
			"stayed paired.")
	return {'url': source.url, 'counts': {**{t: counts.get(t, 0) for t in SUMMARY_TABLES},
		'users': counts['users'], 'userfield_values': counts['userfield_values'], 'files': saved},
		'backup': str(backup)}
