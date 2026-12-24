"""Per-user module access: None, View, Mine, Edit or Manage for each module (table basil_module_access,
migrations 9006 and 9038). Basil's own design, not grocy's: grocy limits actions, never reading, and has no
per-entity rights.

* None hides the module: the server refuses its reads and writes, and the apps leave it out.
* View reads it.
* Mine (Chores and custom entities only, migration 9038) is View plus what's the user's own: on Chores, checking
  off (now or at a time) a chore assigned to them and undoing their own check-offs, never skipping; on a custom
  entity, changing the items one of its people fields (type "user") names them on, though not who those fields
  name, and logging on them. No adding or deleting items. On an entity without a people field it's View.
  /api/basil/me/modules says "view" for it unless asked with ?mine=1, as apps before it knew no such level.
* Edit uses it day to day: consumes, ticks, executes, adds an item to a custom entity.
* Manage sets it up as well: products and locations, the shopping lists themselves, chore
  definitions, meal plan sections, a custom entity's fields.

Dashboards (/api/basil/dashboard) only show figures, so for them View, Edit and Manage are the same: anything
but None shows the page. Each section on it still needs View on its own module (stock, a custom entity).

No row means DEFAULT. Admins (grocy's ADMIN permission) can do everything and have no rows.
A custom entity made after a user exists starts out None for them (hide_new_entity), so a new entity
is admin-only until an admin opens it up.

grocy's action permissions (STOCK_CONSUME and the rest) are answered from these levels, so the checks
already in the routes keep working (UsersService.has_permission). Setting a user's grocy permissions
(the grocy-shaped /users/{id}/permissions routes, and Import from Grocy) works the levels out again
from them (sync_from_grocy).
"""

from __future__ import annotations

LEVELS = ('none', 'view', 'mine', 'edit', 'manage')
DEFAULT = 'edit'

# The modules, in the order the admin page lists them, and the server feature flag each needs (None: always on)
MODULES = (
	('stock', 'Stock', 'FEATURE_FLAG_STOCK'),
	('shopping_list', 'Shopping list', 'FEATURE_FLAG_SHOPPINGLIST'),
	('recipes', 'Recipes', 'FEATURE_FLAG_RECIPES'),
	('meal_plan', 'Meal plan', 'FEATURE_FLAG_RECIPES'),
	('chores', 'Chores', 'FEATURE_FLAG_CHORES'),
	('calendar', 'Calendar', 'FEATURE_FLAG_CALENDAR'),
	('dashboards', 'Dashboards', None),
)
MODULE_NAMES = {m[0]: m[1] for m in MODULES}

# grocy's action permissions, as the module level each needs
ACTIONS = {
	'STOCK': ('stock', 'edit'),
	'STOCK_PURCHASE': ('stock', 'edit'),
	'STOCK_CONSUME': ('stock', 'edit'),
	'STOCK_INVENTORY': ('stock', 'edit'),
	'STOCK_TRANSFER': ('stock', 'edit'),
	'STOCK_OPEN': ('stock', 'edit'),
	'STOCK_EDIT': ('stock', 'edit'),
	'SHOPPINGLIST': ('shopping_list', 'edit'),
	'SHOPPINGLIST_ITEMS_ADD': ('shopping_list', 'edit'),
	'SHOPPINGLIST_ITEMS_DELETE': ('shopping_list', 'edit'),
	'RECIPES': ('recipes', 'edit'),
	'RECIPES_MEALPLAN': ('meal_plan', 'edit'),
	'CHORES': ('chores', 'edit'),
	'CHORE_TRACK_EXECUTION': ('chores', 'edit'),
	'CHORE_UNDO_EXECUTION': ('chores', 'edit'),
	'CALENDAR': ('calendar', 'edit'),
}

# /objects/{entity}: (module, level to read, to add or change, to delete). A read level of None means
# anyone can read it: products, locations and units are shared by every module that lists products.
ENTITIES = {
	'products': ('stock', None, 'edit', 'manage'),
	'product_barcodes': ('stock', None, 'edit', 'edit'),
	'product_barcodes_view': ('stock', None, None, None),
	'products_average_price': ('stock', None, None, None),
	'products_last_purchased': ('stock', None, None, None),
	'product_groups': ('stock', None, 'manage', 'manage'),
	'locations': ('stock', None, 'manage', 'manage'),
	'quantity_units': ('stock', None, 'manage', 'manage'),
	'quantity_unit_conversions': ('stock', None, 'manage', 'manage'),
	'quantity_unit_conversions_resolved': ('stock', None, None, None),
	'shopping_locations': ('stock', None, 'manage', 'manage'),
	'stock': ('stock', 'view', 'edit', 'edit'),
	'stock_log': ('stock', 'view', None, None),
	'stock_current_locations': ('stock', 'view', None, None),
	'shopping_list': ('shopping_list', 'view', 'edit', 'edit'),
	'uihelper_shopping_list': ('shopping_list', 'view', None, None),
	'shopping_lists': ('shopping_list', 'view', 'manage', 'manage'),
	'recipes': ('recipes', 'view', 'edit', 'manage'),
	'recipes_pos': ('recipes', 'view', 'edit', 'edit'),
	'recipes_pos_resolved': ('recipes', 'view', None, None),
	'recipes_nestings': ('recipes', 'view', 'edit', 'edit'),
	'meal_plan': ('meal_plan', 'view', 'edit', 'edit'),
	'meal_plan_sections': ('meal_plan', 'view', 'manage', 'manage'),
	'chores': ('chores', 'view', 'manage', 'manage'),
	'chores_log': ('chores', 'view', None, None),
}
# The meal plan lists recipes by name, so Recipes can be read where the meal plan can
ALSO_READABLE_FROM = {'recipes': ('meal_plan',), 'recipes_pos': ('meal_plan',), 'recipes_pos_resolved': ('meal_plan',),
	'recipes_nestings': ('meal_plan',)}

# The grocy routes that read one module, by the start of their path (under /api)
READ_PATHS = (
	('/stock/shoppinglist', 'shopping_list'),
	('/stock/barcodes/external-lookup', None),  # checked as an edit of Stock
	('/stock', 'stock'),
	('/chores', 'chores'),
	('/recipes', 'recipes'),
	('/calendar', 'calendar'),
)


def takes_mine(module: str) -> bool:
	"""Whether a module has the Mine level: Chores and the custom entities."""
	return module == 'chores' or module.startswith('entity:')


def reported(level: str, mine: bool) -> str:
	"""A level as /api/basil/me/modules gives it: Mine is "view" to an app that didn't ask for it."""
	return 'view' if level == 'mine' and not mine else level


def people_fields(db, entity_id) -> list[dict]:
	"""A custom entity's people fields (type "user"): who an item is."""
	e = db.get('userentities', entity_id)
	if not e:
		return []
	return db.query("SELECT id, name FROM userfields WHERE entity = ? AND type = 'user'", ['userentity-' + e['name']])


def names_user(db, row: dict, user_id: int) -> bool:
	"""Whether one of its entity's people fields names the user on this item (a userobjects row)."""
	from .people_field import ids_of
	for f in people_fields(db, row.get('userentity_id')):
		v = db.one('SELECT value FROM userfield_values WHERE field_id = ? AND object_id = ?', [f['id'], str(row['id'])])
		if v and user_id in ids_of(v['value']):
			return True
	return False


def rank(level: str) -> int:
	return LEVELS.index(level) if level in LEVELS else LEVELS.index(DEFAULT)


def at_least(level: str, needed: str) -> bool:
	return rank(level) >= rank(needed)


def entity_module(entity_id) -> str:
	return f'entity:{entity_id}'


def all_modules(db) -> list[tuple[str, str]]:
	"""Every module as (key, name): the fixed ones, then each custom entity by its caption."""
	out = [(m[0], m[1]) for m in MODULES]
	for e in db.query('SELECT id, name, caption FROM userentities ORDER BY COALESCE(caption, name) COLLATE NOCASE'):
		out.append((entity_module(e['id']), e.get('caption') or e['name']))
	return out


def stored(db, user_id: int) -> dict[str, str]:
	return {r['module']: r['access'] for r in db.query(
		'SELECT module, access FROM basil_module_access WHERE user_id = ?', [user_id])}


def levels(db, user_id: int) -> dict[str, str]:
	"""Every module's level for a user who isn't an admin, the default filled in."""
	have = stored(db, user_id)
	return {key: have.get(key, DEFAULT) for key, _ in all_modules(db)}


def set_levels(db, user_id: int, changes: dict[str, str]):
	"""Sets some of a user's levels. The default is stored as no row."""
	known = {key for key, _ in all_modules(db)}
	for module, access in changes.items():
		if module not in known:
			raise ValueError(f'There is no module {module}')
		if access not in LEVELS:
			raise ValueError(f'{access} is not one of none, view, mine, edit or manage')
		if access == 'mine' and not takes_mine(module):
			raise ValueError('Only Chores and custom entities have Edit Own')
	for module, access in changes.items():
		db.execute('DELETE FROM basil_module_access WHERE user_id = ? AND module = ?', [user_id, module])
		if access != DEFAULT:
			db.insert('basil_module_access', {'user_id': user_id, 'module': module, 'access': access})


def hide_new_entity(db, entity_id, user_ids):
	"""A new custom entity starts out admin-only: every user given here (the ones who aren't admins) gets
	None on it, until an admin opens it up on the admin page."""
	for user_id in user_ids:
		set_levels(db, user_id, {entity_module(entity_id): 'none'})


# ---------------------------------------------------------------------------- from grocy's permissions

# Each module's root permission in grocy's tree; having it, or any permission under it, is Edit
GROCY_ROOTS = {
	'stock': 'STOCK', 'shopping_list': 'SHOPPINGLIST', 'recipes': 'RECIPES', 'meal_plan': 'RECIPES_MEALPLAN',
	'chores': 'CHORES', 'calendar': 'CALENDAR',
}


def from_grocy(db, user_id: int) -> dict[str, str] | None:
	"""A user's levels worked out from their grocy permissions, or None for an admin.

	grocy lets everyone read everything, so nobody comes out with None. A module's permission (its
	root, or any one under it) gives Edit; with MASTER_DATA_EDIT too, Manage; without it, View. Custom
	entities need MASTER_DATA_EDIT to be changed in grocy, so they come out Manage or View.
	"""
	names = {r['permission_name'] for r in db.query(
		'SELECT permission_name FROM user_permissions_resolved WHERE user_id = ?', [user_id])}
	if 'ADMIN' in names:
		return None
	tree = {r['name']: r['parent'] for r in db.query(
		'SELECT p.name, q.name AS parent FROM permission_hierarchy p LEFT JOIN permission_hierarchy q ON q.id = p.parent')}

	def under(name: str, root: str) -> bool:
		while name:
			if name == root:
				return True
			name = tree.get(name)
		return False

	master = 'MASTER_DATA_EDIT' in names
	out = {}
	for module, root in GROCY_ROOTS.items():
		if any(under(n, root) for n in names):
			out[module] = 'manage' if master else 'edit'
		else:
			out[module] = 'view'
	for e in db.query('SELECT id FROM userentities'):
		out[entity_module(e['id'])] = 'manage' if master else 'view'
	return out


def sync_from_grocy(db, user_id: int):
	"""Replaces a user's levels with the ones their grocy permissions give."""
	db.execute('DELETE FROM basil_module_access WHERE user_id = ?', [user_id])
	worked_out = from_grocy(db, user_id)
	if worked_out:
		set_levels(db, user_id, worked_out)


def sync_all_from_grocy(db):
	for u in db.query('SELECT id FROM users'):
		sync_from_grocy(db, u['id'])


def migrate_9006(db):
	"""Migration 9006: the table, and every existing user's levels from their grocy permissions."""
	db.execute('''CREATE TABLE basil_module_access (
		user_id INTEGER NOT NULL,
		module TEXT NOT NULL,
		access TEXT NOT NULL CHECK(access IN ('none', 'view', 'edit', 'manage')),
		PRIMARY KEY (user_id, module)
	)''')
	# A user or custom entity that goes takes its rows with it
	db.execute('''CREATE TRIGGER basil_module_access_user_delete AFTER DELETE ON users
		BEGIN DELETE FROM basil_module_access WHERE user_id = OLD.id; END''')
	db.execute('''CREATE TRIGGER basil_module_access_entity_delete AFTER DELETE ON userentities
		BEGIN DELETE FROM basil_module_access WHERE module = 'entity:' || OLD.id; END''')
	sync_all_from_grocy(db)
