"""The OpenAPI description of basil-server's own API (/api/basil/... and /api/admin/...), and the whole
spec: grocy's (grocy.openapi.json) for the grocy-compatible routes, with Basil's merged in (build_spec).

The models here only describe: routes still read their bodies with deps.json_body and return plain
dicts, so documenting a route never changes what it accepts or sends. The tests check every response
they get from Basil's routes against these schemas (tests/conftest.py), so the description can't
drift from what the server does.

Attach them with doc():

	@router.get('/me/nav', **doc(Nav, tag='Me'))
	@router.put('/me/nav', **doc(Nav, body=Nav, tag='Me'))
"""

from __future__ import annotations

import copy
import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel
from pydantic.json_schema import models_json_schema

from . import spec as grocy_spec

REF = '#/components/schemas/{model}'

# Request bodies documented with doc(body=...), added to the spec's components by build_spec
_bodies: dict[str, type[BaseModel]] = {}


class Model(BaseModel):
	"""Fields the server doesn't list may come too: clients must ignore them."""
	model_config = ConfigDict(extra='allow')


class Error(Model):
	error_message: str


ERRORS = {
	400: 'The request was refused: error_message says why',
	401: 'No API key or session, or a wrong one',
	403: 'The caller may not do this',
	404: 'Not found',
	409: 'Taken by something else: error_message says what',
	429: 'Too many tries: wait a minute',
	424: "Gemini, or another service the server depends on, failed: error_message says why",
	502: "A service the server depends on couldn't be reached",
}


def doc(response: Any = None, *, body: type[BaseModel] | None = None, tag: str, summary: str | None = None,
		status: int = 200, errors=(400, 401, 403), params: list[dict] | None = None, no_auth: bool = False,
		media: str | None = None, passthrough: bool = False, raw_body: str | None = None) -> dict:
	"""Keyword arguments for a route decorator that describe it, without validating anything. passthrough:
	the route passes another service's answers on, errors included. raw_body: the body is a file of this type."""
	responses: dict = {}
	if media:
		responses[status] = {'description': 'OK', 'content': {media: {'schema': {'type': 'string'}}}}
	elif response is not None:
		responses[status] = {'model': response, 'description': 'OK'}
	elif status == 204:
		responses[204] = {'description': 'Done, nothing to return'}
	# Any signed-in route can refuse the key or session (401), or acting as someone (403, or 400 for a user who
	# doesn't exist), and any body can be malformed (400)
	codes = set(errors) | (set() if no_auth or passthrough else {400, 401, 403})
	if body is not None or raw_body:
		codes.add(400)
	for code in sorted(codes):
		responses[code] = {'model': Error, 'description': ERRORS[code]}
	extra: dict = {}
	if body is not None:
		_bodies[body.__name__] = body
		extra['requestBody'] = {'required': True,
			'content': {'application/json': {'schema': {'$ref': REF.format(model=body.__name__)}}}}
	elif raw_body:
		extra['requestBody'] = {'required': True, 'content': {raw_body: {'schema': {'type': 'string', 'format': 'binary'}}}}
	if params:
		extra['parameters'] = params
	if no_auth:
		extra['security'] = []
	out = {'responses': responses, 'tags': [tag]}
	if status != 200:
		out['status_code'] = status
	if summary:
		out['summary'] = summary
	if extra:
		out['openapi_extra'] = extra
	return out


def query(name: str, description: str, schema: dict | None = None, required: bool = False) -> dict:
	return {'name': name, 'in': 'query', 'required': required, 'description': description,
		'schema': schema or {'type': 'string'}}


Level = Literal['none', 'view', 'mine', 'edit', 'manage']


# ---------------------------------------------------------------- /api/basil/me

class MeOptions(Model):
	scan_only: bool = Field(description='Show Scan alone, with no tabs or menu')
	ai_allowed: bool = Field(description="May use AI: the server's Gemini key, or a key of their own")


class Modules(RootModel[dict[str, Level]]):
	"""The caller's level for each module (stock, shopping_list, recipes, meal_plan, chores, calendar)
	and each custom entity (entity:<id>). A module the server has switched off is "none"."""


class KeyName(Model):
	name: str = Field(description='What the phone calls itself, such as "Pixel 8"')


class KeyRenamed(Model):
	renamed: bool = Field(description="false: the key already had a name someone typed, which is kept")
	description: str | None


class Nav(Model):
	items: list[str] = Field(description='Menu ids in order: "scan", "stock", "plan", "shop", "recipes", '
		'"chores" or "entity/<id>". [] is the default order')


class Start(Model):
	screen: str | None = Field(None, description='A menu id, as in Nav. null is each app\'s default')


class Views(Model):
	stock_sort: Literal['smart', 'due', 'purchased', 'name'] | None = None
	stock_view: Literal['list', 'grid', 'tiles'] | None = Field(None, description='How Stock shows products, as a custom entity\'s view. null is the apps\' default (grid)')
	chores_view: Literal['when', 'person'] | None = None
	chores_mine: bool | None = None
	plan_days: Literal[1, 3, 5, 7] | None = Field(None, description='How many days Plan shows at a time. null is the apps\' default')
	entities: dict[str, Literal['list', 'grid', 'tiles'] | None] | None = Field(None,
		description='Each custom entity\'s view, by its id. null resets one')


# ---------------------------------------------------------------- /api/basil: devices

class PairRequest(Model):
	code: str = Field(description='The pairing code from the admin page')
	kind: Literal['capture', 'bulk'] = 'capture'
	name: str | None = None
	hostname: str | None = None
	hardware_id: str | None = None
	version: str | None = None


class DeviceRef(Model):
	id: int
	name: str
	kind: Literal['capture', 'bulk']


class DeviceUser(Model):
	id: int | None
	username: str | None


class Broker(Model):
	host: str | None = None
	port: int | None = None
	username: str | None = None
	tls: bool | None = None
	topic_prefix: str | None
	client_id: str


class DeviceConfig(Model):
	device: DeviceRef
	config_version: int = Field(description='Goes up when an admin changes the device: fetch the config again')
	user: DeviceUser
	settings: dict[str, Any]
	mqtt: Broker | None = Field(description='null for a device that uses no broker (Basil Bulk)')


class Paired(DeviceConfig):
	api_key: str = Field(description="The device's own API key")


class Heartbeat(Model):
	version: str | None = None
	scanner_connected: bool | None = None
	queue_depth: int | None = None
	last_scan: str | None = None
	last_result: str | None = None
	uptime_sec: int | None = None
	item_count: int | None = None
	sync_age_sec: int | None = None
	admin_url: str | None = Field(None, description="The device's own web admin page, for the server's admin page to link to")


class ConfigVersion(Model):
	config_version: int


class BulkItem(Model):
	id: int
	name: str
	amount: float = Field(description="Stock in the product's stock unit; 0 for none")
	min_stock_amount: float = Field(description='0: no minimum set')
	unit: str | None = Field(description="The stock unit's name")
	unit_plural: str | None = Field(description="Its plural, or the name when it has none")


class BulkItems(Model):
	items: list[BulkItem]


# ---------------------------------------------------------------- /api/basil: lookups and items

class Attribution(Model):
	id: str = Field(description='The source: a barcode catalog (openfoodfacts), a lookup database (musicbrainz), gemini, or menus-<service>')
	what: str = Field(description='What Basil has from it: "Product data and pictures"')
	who: str = Field(description='Who to credit: "Open Food Facts contributors"')
	license: str = Field(description='Its licence or terms, short: "ODbL · photos CC BY-SA"')
	url: str = Field(description='Its site, to link')


class Attributions(Model):
	attributions: list[Attribution] = Field(description='The sources in use on this server, for Settings › About › '
		'Attributions: barcode catalogs that are on, lookup databases a custom field uses, Gemini while the server '
		'has a key, and school menu services a school uses')


class BarcodeHit(Model):
	source: str = Field(description='openfoodfacts, openproductsfacts or upcitemdb')
	name: str
	brand: str | None = None
	categories: str | None = None
	notes: str | None = None
	image_url: str | None = None


class LookupAttribute(Model):
	id: str
	name: str
	type: Literal['text', 'number', 'image']


class LookupSource(Model):
	id: str = Field(description='books, music, vehicles, products, papers, movies')
	name: str
	code: str = Field(description='What the code is called: ISBN, Barcode, VIN')
	hint: str
	attributes: list[LookupAttribute]


class LookupSources(Model):
	sources: list[LookupSource]


class DatabaseNotice(Model):
	name: str
	notice: str = Field(description='The sentence the database asks apps to show')
	logo: str = Field(description="The address of the database's logo, to show with the notice")
	url: str = Field(description="The database's site, for the logo to link to")


class LookupResult(Model):
	source: str
	code: str
	found_in: str | None = Field(description='The public database that knew the code')
	values: dict[str, Any] = Field(description="Every attribute's id, '' when unknown")
	attribution: DatabaseNotice | None = Field(None, description="When the answer uses TMDB's data: its logo and "
		'notice, which its terms ask the app to show with it')


class EntityRef(Model):
	id: int
	name: str
	caption: str | None


class ItemByCode(Model):
	entity: EntityRef
	object: dict[str, Any] = Field(description='The item (a userobject), with "userfields" and "basil_code"')


class ItemCode(Model):
	code: str | None = Field(None, description='A code to give the item (a pre-printed sticker). Left out or "": '
		"its entity's next number. null takes the code away")


class ItemCodeSet(Model):
	code: str | None


class LabelData(Model):
	"""What was sent to the label printer webhook, plus the server's LABEL_PRINTER_PARAMS."""
	product: str
	grocycode: str


# ---------------------------------------------------------------- /api/admin: sign-in and you

class Login(Model):
	username: str
	password: str


class PublicUser(Model):
	id: int
	username: str
	first_name: str | None
	last_name: str | None
	display_name: str | None


class Session(Model):
	token: str = Field(description='Send it as BASIL-SESSION')
	user: PublicUser


class Https(Model):
	port: int
	names: list[str]
	expires: str


class Provider(Model):
	id: str
	name: str
	on: bool


class LabelPrinter(Model):
	webhook: str | None
	source: str | None
	run_server: bool
	suggested: str | None


class ShoppingAutoAdd(Model):
	enabled: bool = Field(description='Products below their minimum go on the shopping list after any change, whoever makes it')
	list_id: int = Field(description='The shopping list they go on')


class AdminMe(Model):
	https: Https | None
	user: PublicUser
	auth: Literal['key', 'session']
	is_admin: bool
	acting_by: PublicUser | None = Field(description='The admin acting as this user, or null')
	default_password: bool = Field(description='Still the default password: the admin page asks to change it')
	server_version: str
	grocy_api_version: str
	home_assistant: dict[str, Any] | None
	lan_address: str | None
	public_url: str | None
	barcode_lookup: bool
	barcode_providers: list[Provider]
	label_printer: LabelPrinter
	shopping_auto_add: ShoppingAutoAdd


class PasswordChange(Model):
	current_password: str
	new_password: str = Field(description='At least 8 characters, and not the default')


class Settings(Model):
	"""Any may be left out; "" clears it."""
	public_url: str | None = None
	gemini_api_key: str | None = None
	tmdb_api_key: str | None = Field(None, description='A TMDB API key or read access token, for the movies lookup')
	barcode_providers: list[dict[str, Any]] | None = Field(None,
		description='[{"id": "openfoodfacts", "on": true}, ...]: the catalogs\' order and switches')
	barcode_lookup: bool | None = Field(None, description='From before 0.6.1: every catalog on or off')
	label_printer_webhook: str | None = None
	off_user_id: str | None = Field(None, description="The server's Open Food Facts account: its username, not its email")
	off_password: str | None = Field(None, description='Its password: stored on the server, never returned')
	off_contact_email: str | None = Field(None, description="What Open Food Facts' User-Agent names: Basil/<version> (<email>)")
	off_staging: bool | None = Field(None, description="Send to OFF's staging server, world.openfoodfacts.net, to try it out")
	shopping_auto_add_below_min: bool | None = Field(None,
		description='For the whole household: add products below their minimum to the shopping list after any change')
	shopping_auto_add_list_id: int | None = Field(None, description='The shopping list they go on')


class GeminiStatus(Model):
	configured: bool
	hint: str | None = Field(description="The key's last characters")
	source: str | None
	allowed_user_ids: list[int]


class TmdbStatus(Model):
	configured: bool
	hint: str | None = Field(description="The key's last characters")
	source: str | None = Field(description='settings (the admin page), environment (BASIL_TMDB_API_KEY) or null')
	attribution: DatabaseNotice


class OffAccount(Model):
	configured: bool = Field(description='A username and password are set: the off_contribute feature is on')
	user_id: str | None
	source: Literal['settings', 'environment'] | None = Field(description='The admin page, or BASIL_OFF_USER_ID and BASIL_OFF_PASSWORD')
	contact_email: str | None
	staging: bool
	server: str
	user_agent: str = Field(description='What every call to Open Food Facts says it is, reads included')


class OffSignIn(Model):
	ok: bool = Field(description='Open Food Facts took the username and password')
	server: str


class Allowed(Model):
	allowed: bool


class ModuleLevel(Model):
	key: str = Field(description='A module, or entity:<id>')
	name: str
	access: Level
	takes_mine: bool = Field(description='Whether it has the Edit Own level (mine): Chores and custom entities')
	people_fields: int | None = Field(None, description="A custom entity's people fields; with none, Edit Own there is View")


class UserModules(Model):
	is_admin: bool
	scan_only: bool
	service: bool = Field(description="A device or integration, not a person: it isn't listed among the household's people")
	modules: list[ModuleLevel]


class UserModulesChange(Model):
	is_admin: bool | None = None
	scan_only: bool | None = None
	service: bool | None = None
	modules: dict[str, Level] | None = Field(None, description='{"stock": "view", "entity:3": "none"}')


# ---------------------------------------------------------------- /api/admin: API keys

class ApiKey(Model):
	id: int
	description: str | None
	user_id: int
	username: str | None
	key_type: str
	expires: str | None
	last_used: str | None
	row_created_timestamp: str | None
	api_key_preview: str = Field(description='The last four characters: ****1a2b')


class NewKey(Model):
	description: str | None = None
	user_id: int | None = Field(None, description="Another user's (ADMIN): the caller's by default")
	expires: str | None = Field(None, description='YYYY-MM-DD HH:MM:SS; never by default')


class CreatedKey(Model):
	id: int
	api_key: str
	user_id: int
	description: str | None
	expires: str | None


class KeySecret(Model):
	id: int
	api_key: str


class KeyRename(Model):
	description: str | None


# ---------------------------------------------------------------- /api/admin: school menu

class SchoolMenuSettings(Model):
	service: str = Field(description='mealviewer, nutrislice, schoolcafe, healthepro or ical')
	school: str = Field(description="The school as the service knows it: MealViewer's name, e.g. ExampleElementary, a menu page's address, "
		"SchoolCafé's district, or a calendar link")
	building: str | None = Field(None, description="The school's name within its district (SchoolCafé)")
	meals: dict[str, int] = Field(description='Menu (Lunch, Breakfast) -> the meal it goes in (meal_plan_sections.id)')
	show_types: list[str] | None = Field(description="The item types that go in the note; null: every type that isn't a side")
	source: dict[str, Any] | None = Field(None, description='The ids the service needs, found when the settings were saved')
	users: list[int] = Field([], description="Who eats there (users.id): the school's meals come tagged with them")
	users_off: list[int] = Field([], description="Those of users who don't have the school's meals by default (they bring "
		"their own): its meals come with them untagged")


class SchoolMenuService(Model):
	id: str
	label: str
	typed: bool = Field(description='Whether its menus have item types to choose from (a calendar has none)')
	building: bool = Field(description="Whether it also needs the school's name (SchoolCafé)")


class SchoolMenuStatus(Model):
	at: str
	ok: bool
	message: str | None = None
	service: str | None = None
	school: str | None = None
	school_name: str | None = None
	added: int | None = None
	updated: int | None = None
	removed: int | None = None
	school_days: int | None = None
	schools: list[dict[str, Any]] | None = Field(None, description='With several schools, each one\'s own: the fields above')


class SchoolMenuMeal(Model):
	id: int
	name: str


class SchoolMenu(Model):
	settings: SchoolMenuSettings | None = Field(description='The first school, as before 0.8.8')
	schools: list[SchoolMenuSettings] = Field(description='Each school whose menu goes in the meal plan')
	status: SchoolMenuStatus | None
	meals: list[SchoolMenuMeal] = Field(description="The meal plan's meals, to choose from")
	services: list[SchoolMenuService] = Field(description='The menu services a school can use')
	users: list[SchoolMenuMeal] = Field(description="The server's users, to choose who eats at each school ({id, name})")


class SchoolMenuChange(Model):
	schools: list[dict[str, Any]] | None = Field(None, description='Each school, with the fields below; [] clears them. '
		'Left out: the fields below are the one school')
	users: list[int] | None = Field(None, description='Who eats there (users.id)')
	users_off: list[int] | None = Field(None, description="Those of users whose school meals come untagged: they usually bring their own")
	service: str | None = Field(None, description='mealviewer (the default), nutrislice, schoolcafe, healthepro or ical')
	school: str | None = Field(None, description="MealViewer name or page address, the menu page's address, SchoolCafé's district, "
		"or a calendar link; empty clears everything")
	building: str | None = Field(None, description="The school's name, for SchoolCafé")
	meals: dict[str, int | None] | None = Field(None, description='{"Lunch": 5, "Breakfast": null}')
	show_types: list[str] | None = Field(None, description='The item types that go in the note, e.g. ["ENTREES"]; left out: the mains')


class SchoolMenuType(Model):
	type: str = Field(description='As the district names it, upper-cased: ENTREES, VEGETABLES, COMMUNITY...')
	examples: list[str]
	items: int = Field(description='How many items of this type the next four weeks have')
	side: bool = Field(description='Whether Basil takes it for a side')
	shown: bool = Field(description='Whether its items go in the note, as saved (or by default)')


class SchoolMenuTypes(Model):
	service: str
	school: str
	school_name: str
	typed: bool = Field(description='False for a source without item types: then types is empty and every item shows')
	types: list[SchoolMenuType]


class HiddenSchoolMeal(Model):
	day: str = Field(description='YYYY-MM-DD')
	section_id: int = Field(description='The meal it goes in (meal_plan_sections.id)')
	note: str = Field(description='What the school serves that day')


class HiddenSchoolMeals(Model):
	meals: list[HiddenSchoolMeal]


class SchoolMealShow(Model):
	day: str = Field(description='YYYY-MM-DD')
	section_id: int


class SchoolMealShown(Model):
	created_object_id: int = Field(description='Its meal_plan entry')


class SchoolMealKid(Model):
	id: int = Field(description='users.id')
	name: str = Field(description='Their first name, or username')
	on: bool = Field(description="Whether they're having this meal")


class SchoolMealKids(Model):
	kids: list[SchoolMealKid] = Field(description="The school's users, as the meal_plan row's basil_school_kids")


class SchoolMealKidsChange(Model):
	kids: list[int] = Field(description="Who's having it: user ids, of the school's users")


class FieldLogField(Model):
	id: int = Field(description='userfields.id')
	name: str
	caption: str
	unit: str = Field(description='What an entry counts, e.g. minutes; may be empty')
	step: float = Field(description='How much + logs')


class FieldLogPerson(Model):
	id: int = Field(description='users.id')
	name: str = Field(description='Their first name, or username')


class FieldLogEntry(Model):
	id: int
	field_id: int
	object_id: str = Field(description='The item, userobjects.id')
	user_id: int | None = Field(description='Who it was; null for the total a field held when it became a log')
	amount: float
	at: str = Field(description='When, YYYY-MM-DD HH:MM:SS, server time')
	note: str | None = None


class PeoplePreview(Model):
	kept: int = Field(description='How many items name someone the field would keep')
	unmatched: list[str] = Field(description='The names in it that match no one (or more than one), dropped by the change')


class FieldLog(Model):
	fields: list[FieldLogField] = Field(description="The entity's log fields")
	people: list[FieldLogPerson]
	entries: list[FieldLogEntry] = Field(description='Newest first')
	me: int = Field(description="The caller's user id, who an app logs for unless another is picked")
	manage: bool = Field(description='Whether the caller manages the list, and so may log, and delete entries, for anyone. '
		'Without it, only for themselves')


class FieldLogAdd(Model):
	field_id: int
	object_id: int
	user_id: int | None = Field(None, description="Who it was; the caller's user when left out")
	amount: float | None = Field(None, description="How much; the field's step when left out; below 0 takes some off")
	at: str | None = Field(None, description='When; now when left out. A date alone is noon that day')
	note: str | None = None


class FieldLogAdded(Model):
	entry: FieldLogEntry
	total: float = Field(description="The item's new total, now the field's value")


class FieldLogRemoved(Model):
	object_id: str
	total: float


# ---------------------------------------------------------------- /api/basil/dashboard

class DashboardBucket(Model):
	start: str = Field(description='First day, YYYY-MM-DD')
	end: str = Field(description='Last day, YYYY-MM-DD')
	label: str = Field(description='What a chart writes under it: "Dec 15", or "Dec" by month')


class DashboardKpi(Model):
	key: str = Field(description='spent, thrown_out, thrown_out_value, used_in_time, bought, used; added, log:<field id>')
	label: str = Field(description='What the apps call it, e.g. "Thrown out"')
	kind: Literal['money', 'percent', 'count', 'amount'] = Field(description='money in the currency; percent from 0 to 100; '
		'amount in unit')
	value: float | None = Field(description='Over the period; null where there was nothing to work it out from')
	previous: float | None = Field(description='Over the period of the same length just before')
	better: Literal['up', 'down'] | None = Field(description='Which way is good; null for neither')
	unit: str | None = Field(None, description="A Log field's unit, e.g. minutes")
	detail: str | None = Field(None, description='A line under the figure, e.g. "9 of 120 things finished"')


class DashboardSeries(Model):
	label: str = Field(description='e.g. "Used", or a person')
	values: list[float] = Field(description='One per bucket')


class DashboardRow(Model):
	label: str
	value: float


class DashboardChart(Model):
	key: str
	title: str
	type: Literal['bars', 'breakdown'] = Field(description='bars: series over the buckets, stacked; breakdown: rows, biggest first')
	kind: Literal['money', 'percent', 'count', 'amount']
	unit: str | None = None
	series: list[DashboardSeries] | None = Field(None, description='For bars')
	rows: list[DashboardRow] | None = Field(None, description='For a breakdown')


class DashboardSection(Model):
	key: str = Field(description='stock, or entity:<id>')
	title: str
	entity_id: int | None = Field(description='The custom entity, userentities.id; null for stock')
	kpis: list[DashboardKpi]
	charts: list[DashboardChart]


class Dashboard(Model):
	days: int
	from_: str = Field(alias='from', description='First day of the period, YYYY-MM-DD')
	to: str = Field(description='Last day, today unless asked for another')
	previous_from: str = Field(description='The period just before, of the same length')
	previous_to: str
	bucket: Literal['day', 'week', 'month'] = Field(description='By day up to 14 days, by week (from Monday) up to 120, by month beyond')
	buckets: list[DashboardBucket]
	currency: str = Field(description="The server's currency, e.g. USD")
	sections: list[DashboardSection] = Field(description='Stock, if the caller can view it, then each custom entity on the '
		'dashboard that they can view')


class DashboardInsight(Model):
	tone: Literal['good', 'bad', 'neutral'] = Field(description='good news, something to improve, or neither')
	text: str = Field(description='One short sentence')


class DashboardInsights(Model):
	section: str = Field(description='stock, or entity:<id>')
	days: int
	from_: str = Field(alias='from', description='First day of the period, YYYY-MM-DD')
	to: str
	insights: list[DashboardInsight] = Field(description='1 to 4, most important first')
	model: str = Field(description='The Gemini model that wrote them')
	generated_at: str = Field(description='When Gemini wrote them, UTC')
	cached: bool = Field(description='Kept from an earlier call for the same figures, rather than asked for now')


class RecipeSteps(Model):
	steps: list[str] = Field(description='In order, plain text')
	saved: bool = Field(description="Basil's saved steps; false: read from the recipe's description (none saved yet, or it was edited elsewhere)")


class RecipeStepsChange(Model):
	steps: list[str] = Field(description='In order; blank ones are dropped, [] clears them')


class TextIngredient(Model):
	name: str = Field(description='The food, as written, e.g. "tortillas"')
	amount_text: str | None = Field(None, description='How much, as written, e.g. "6" or "2 cloves"; null when none')
	note: str | None = Field(None, description='The rest of the line, e.g. "warmed"')


class TextIngredients(Model):
	ingredients: list[TextIngredient] = Field(description='In order: ingredients linked to no product, so no stock is checked for them')


class RecipePicture(Model):
	picture_file_name: str = Field(description="The recipe's new picture, in recipepictures (recipes.picture_file_name)")


class RecipeShare(Model):
	shared: bool = Field(description='Anyone with the link can see the recipe')
	token: str | None = Field(description="The link's secret, a random UUID; null when not shared")
	path: str | None = Field(description='The page on the server: /share/<token>; null when not shared')
	url: str | None = Field(description="The whole link, at the server's public address (the admin page's Public address); "
		'null when not shared or when the server has none: then the client puts the address it knows in front of path')


class SharedIngredient(Model):
	name: str
	amount: float = Field(description="For the recipe's servings, in unit")
	unit: str | None
	unit_plural: str | None
	amount_text: str | None = Field(description='Written to be read as it is ("a pinch"): shown instead of the amount, and never scaled')
	note: str | None
	group: str | None = Field(description='The ingredient group it is listed under; null for none')


class SharedRecipe(Model):
	name: str
	servings: float = Field(description='What the amounts are for')
	picture: bool = Field(description='It has a picture, at /basil/shared/{token}/picture')
	ingredients: list[SharedIngredient]
	steps: list[str] = Field(description='The instructions, in order, plain text')


# ---------------------------------------------------------------- /api/basil/off: sharing with Open Food Facts

OffField = Literal['product_name', 'brands', 'quantity']
OffImage = Literal['front', 'ingredients', 'nutrition']


class OffFields(Model):
	product_name: str | None = Field(description="The product's name as printed on the package")
	brands: str | None = Field(description='Brands, comma-separated')
	quantity: str | None = Field(description='The package\'s quantity with its unit, as printed ("500 g")')


class OffProductState(Model):
	fields: dict[str, str | None] = Field(description='What OFF has for product_name, brands and quantity; null where it has nothing')
	images: dict[str, bool] = Field(description='Whether OFF has a front, ingredients and nutrition photo')


class OffContribution(Model):
	id: int
	barcode: str
	status: Literal['sent', 'partial', 'failed', 'declined'] = Field(description='partial: the fields went but a photo '
		"didn't; declined: someone chose Not this one")
	fields: dict[str, str] = Field(description='Exactly what was sent')
	images: list[str] = Field(description='The photos OFF took')
	server: str
	error: str | None
	created: str
	created_by: int | None
	created_by_name: str | None


class OffBarcode(Model):
	barcode: str
	reachable: bool = Field(description="Whether OFF answered; if not, error says why and there's nothing else to go on")
	error: str | None = None
	known: bool | None = Field(description='Whether OFF knows the barcode; null when it could not be asked')
	off: OffProductState | None = Field(description='What OFF has; null when it does not know the barcode')
	missing_fields: list[OffField] = Field(description='The fields OFF lacks, which Basil may fill; it never overwrites one OFF has')
	missing_images: list[OffImage] = Field(description='The photos OFF lacks')
	would_fill: dict[str, str] = Field(description="Basil's own values for the missing fields, to be checked against the package")
	contributions: list[OffContribution] = Field(description='Every earlier try for this barcode on this server, newest first')
	declined: bool = Field(description='Someone chose Not this one')
	offer: bool = Field(description='Whether to offer Share with Open Food Facts: OFF lacks something and nobody declined')


class OffPreview(Model):
	product_id: int
	name: str | None
	server: str = Field(description='world.openfoodfacts.org, or the staging server world.openfoodfacts.net')
	prefill: OffFields = Field(description="Basil's values to start the dialog from; quantity is always null, for the person to read off the package")
	barcodes: list[OffBarcode] = Field(description="The product's barcodes OFF could know (not a store's own label), at most 5")
	offer: bool = Field(description='Any barcode is offered')


class OffPhotos(Model):
	"""Each a JPEG, PNG or WebP of at least 640x160 pixels, at most 6 MB, as base64 or a data: URL, taken now."""
	front: str = Field(description='Required')
	ingredients: str | None = None
	nutrition: str | None = None


class OffSend(Model):
	barcode: str = Field(description="One of the product's barcodes")
	product_name: str | None = None
	brands: str | None = None
	quantity: str | None = None
	lang: str | None = Field(None, description="The package's language, two letters; en if left out")
	photos: OffPhotos
	confirmed: bool = Field(description='Must be true: the person took these photos and read these details off the package, '
		"and shares them under OFF's open licences")


class OffSent(Model):
	id: int = Field(description='The contribution recorded')
	status: Literal['sent', 'partial']
	barcode: str
	server: str
	created: bool = Field(description='OFF did not know the barcode, so this made the product there')
	fields: dict[str, str] = Field(description='What was sent (with lang and lc for a new product)')
	images: list[str] = Field(description='The photos OFF took')
	skipped: list[str] = Field(description='Fields and photos left out: OFF already had them, or they were sent before')
	error: str | None = Field(description='For partial: the photos that failed, which a retry sends')


class OffDecline(Model):
	barcode: str | None = Field(None, description='One barcode; every one the product has if left out')


class OffDeclined(Model):
	barcodes: list[str]


class RecipeRequest(Model):
	recipe_id: int
	count: int = Field(description='How many people asked for it; 0 for none')
	mine: bool = Field(description='The caller is one of them')
	by: list[str] = Field(description="Who else asked, A to Z: everyone but the caller (mine says whether they did). "
		"Named as the apps name people elsewhere: first name, with a last initial (Sam K.) when two people share it, "
		"or the full last name when that clashes too; no first name, the display name")


class RecentProduct(Model):
	id: int
	name: str
	brand: str | None
	product_group_id: int | None
	location_id: int
	picture_file_name: str | None
	active: bool
	created: str = Field(description='When it was made, YYYY-MM-DD HH:MM:SS, server time')
	created_by: int | None = Field(description='users.id of whoever made it; null when the server can\'t tell (made before 0.8.30)')
	created_by_name: str | None = Field(description='Their name, as the apps name people elsewhere (first name, Sam K. on a clash); null for none')
	created_via: str | None = Field(description='How they were connected: "Basil Capture · Kitchen", "Basil Bulk · Garage", the name '
		'of a phone\'s or tool\'s API key, "Basil Web" for a signed-in session; null when the server can\'t tell')


class RecentProducts(Model):
	count: int = Field(description='How many are waiting')
	items: list[RecentProduct] = Field(description='The products waiting to be looked over, newest first')


# ---------------------------------------------------------------- /api/basil/activity

class ActivitySource(Model):
	id: str = Field(description='products, stock, shopping, recipes, meal_plan, chores, entity:{id} for a custom entity, admin')
	label: str = Field(description='As the apps show it: "New products", "Stock", a custom entity\'s caption, "Admin"')


class ActivityItem(Model):
	id: str = Field(description='Unique across sources, e.g. "stock_log:812"; with at, it orders entries sharing a moment')
	source: str = Field(description='Which source it belongs to (ActivitySource.id)')
	at: str = Field(description='When, YYYY-MM-DD HH:MM:SS, server time')
	text: str = Field(description='What happened, as the apps show it: "Added Milk", "Did Take out the trash", "Signed in"')
	detail: str | None = Field(description='A second line: "2 Pieces · Fridge", "For Fri, Dec 26 · Dinner"; null for none')
	user_id: int | None = Field(description="users.id of who did it; null when the server can't tell")
	user_name: str | None = Field(description='Their name, as the apps name people elsewhere; null for none')
	via: str | None = Field(description='How they were connected: "Basil Capture · Kitchen", "Basil Web", an API key\'s name, '
		'"School menus" for a meal the school menu sync added (with no user); '
		"null when the server can't tell (rows from before 0.8.32, other than new products)")
	undone: bool = Field(description='It was undone afterwards (a stock change or a chore)')
	needs_review: bool | None = Field(None, description='New products only: still waiting on Recently added to be looked over')
	product_id: int | None = Field(None, description='The product it concerns, where there is one')
	transaction_id: str | None = Field(None, description='Stock only: the stock_log transaction, for '
		'POST /api/stock/transactions/{transactionId}/undo while undone is false; null for a row from before grocy kept '
		'transactions, which POST /api/stock/bookings/{bookingId}/undo takes by the number in id')
	recipe_id: int | None = Field(None, description='The recipe it concerns, where there is one')
	object_id: int | str | None = Field(None, description="The custom entity item it concerns, for an entity's entries")


class ActivityPerson(Model):
	id: int = Field(description='users.id, for the user filter')
	name: str = Field(description='As the apps name people elsewhere')


class Activity(Model):
	sources: list[ActivitySource] = Field(description='The sources the caller may see: the modules they manage (all, for an admin), '
		'and Admin for an admin')
	items: list[ActivityItem] = Field(description='Newest first')
	next: str | None = Field(description='Pass as before for the page after this one; null on the last page')
	waiting: int | None = Field(description='How many new products wait to be looked over (Recently added), for a caller with '
		'Manage on stock; null for anyone else')
	people: list[ActivityPerson] = Field(description='Everyone, for the user filter: people by name, then service accounts '
		'(feature "activity_filters")')
	devices: list[str] = Field(description='Every device entries came from, as their via says it, for the via filter; '
		'"School menus" once the school menu sync has added meals (feature "activity_filters")')


class RecentCount(Model):
	count: int = Field(description='How many products are waiting to be looked over')


class ProductsReviewed(Model):
	product_ids: list[int] | None = Field(None, description='The products looked over (at most 1000)')
	all: bool | None = Field(None, description='true: every product waiting, in place of product_ids')


class ChoreExecutionsDelete(Model):
	execution_ids: list[int] = Field(description='chores_log ids to remove (at most 5000)')


class ChoreExecutionsDeleted(Model):
	deleted: int = Field(description='How many were in the log and are now gone')


class ProductsReviewedResult(Model):
	reviewed: int = Field(description='How many of them were waiting')
	count: int = Field(description='How many are still waiting')


class RecipeRequests(Model):
	requests: list[RecipeRequest] = Field(description='Each requested recipe, most wanted first, then the most recently asked for')


class IdeaIngredient(Model):
	name: str = Field(description='The ingredient, e.g. "spinach"')
	amount: float | str | None = Field(None, description='How much, e.g. 200, "1 1/2"; text like "a pinch" is shown as written')
	unit: str | None = Field(None, description='e.g. "g", "tbsp", "cups"; empty: the product\'s own unit')
	stock_item: str | None = Field(None, description='The product it is, by name, when the idea was made from the stock list')
	from_: Literal['stock', 'staple', 'buy'] | None = Field(None, alias='from', description='staple: a pantry staple, left out if no product matches')
	note: str | None = None


class RecipeFromIdea(Model):
	name: str
	servings: float = Field(1, description='How many the amounts are for')
	steps: list[str] = Field(default_factory=list)
	ingredients: list[IdeaIngredient] = Field(default_factory=list)
	create_products: bool = Field(True, description='false: make no product; an ingredient no product matches is kept as a '
		'text-only ingredient (/recipes/{id}/text-ingredients). For a recipe imported from a photo or file')


class MadeIngredient(Model):
	name: str
	product_id: int | None = Field(description='Its product; null when skipped')
	product_name: str | None
	created: bool = Field(description='A new product was made for it')
	skipped: bool = Field(description='Left out: a staple or water no product matches, or a new one the user may not add')
	text: bool = Field(description='Kept as a text-only ingredient: no product matches and create_products was false')


class RecipeMade(Model):
	created_object_id: int = Field(description='The new recipe (recipes.id)')
	ingredients: list[MadeIngredient]


class AmountCheck(Model):
	recipe_pos_id: int = Field(description='The ingredient row (recipes_pos.id)')
	recipe_id: int
	product_id: int
	kind: str = Field(description='"piece": stored as whole stock units though the product has a unit for one piece, '
		'so likely meant as that many pieces; "bulk": 2 or more of a stock unit like a Bag or a Loaf, with no unit for one piece')
	amount: int = Field(description='The number as stored, in qu_id')
	qu_id: int = Field(description="The product's stock unit")
	fix_qu_id: int | None = Field(description='For "piece": the unit the fix shows the same number in')
	fix_amount: float | None = Field(description='For "piece": what the fix stores, in the stock unit')


class AmountChecks(Model):
	checks: list[AmountCheck]


class AmountCheckAction(Model):
	action: str = Field(description='"fix": as the check says (for "piece", the same number in the piece unit; for "bulk", '
		'only check that some is in stock, showing the number as written); "keep": the amount is right, stop asking')


class SchoolMenuSynced(Model):
	school: str = Field(description='The first school synced')
	school_name: str
	added: int = Field(description="Every school's, added up")
	updated: int
	removed: int
	school_days: int = Field(description='School days found in the next 14')
	schools: list[dict[str, Any]] | None = Field(None, description='With several schools, each one\'s own: service, school, '
		'school_name, ok, and the counts or message')


# ---------------------------------------------------------------- /api/admin: MQTT and devices

class MqttBroker(Model):
	host: str
	port: int
	username: str | None
	tls: bool
	password_set: bool


class MqttSettings(Model):
	broker: MqttBroker | None


class MqttChange(Model):
	host: str | None = Field(None, description='Empty clears everything')
	port: int | None = None
	username: str | None = None
	password: str | None = Field(None, description='Left out keeps the saved one')
	tls: bool | None = None


class MqttTested(Model):
	ok: bool
	host: str
	port: int


class Device(Model):
	id: int
	name: str
	kind: Literal['capture', 'bulk']
	user_id: int
	username: str | None = None
	topic_prefix: str | None
	settings: dict[str, Any]
	config_version: int
	hardware_id: str | None
	hostname: str | None
	version: str | None
	status: dict[str, Any] | None = Field(description='The last heartbeat')
	last_seen: str | None
	online: bool | None = None


class PairingCodeRequest(Model):
	url: str | None = Field(None, description='The address devices reach the server at; the public address by default')
	kind: Literal['capture', 'bulk'] = 'capture'


class PairingCode(Model):
	code: str
	expires_in: int = Field(description='Seconds')
	expires: str
	url: str
	payload: str = Field(description='basilpair:<url>/<code>')
	qr_svg: str


class DeviceChange(Model):
	name: str | None = None
	user_id: int | None = None
	topic_prefix: str | None = None
	settings: dict[str, Any] | None = None


# ---------------------------------------------------------------- /api/admin: import, database

class GrocySource(Model):
	url: str = Field(description="grocy's address")
	api_key: str = Field(description='An API key of a grocy admin')


class ImportCheck(Model):
	url: str
	grocy_version: str | None
	user: str | None
	counts: dict[str, int]
	warnings: list[str]


class ImportJob(Model):
	state: Literal['idle', 'running', 'done', 'failed']
	step: str
	done: int
	total: int
	started: str | None
	finished: str | None
	error: str | None
	notes: list[str]
	summary: dict[str, Any] | None


class DatabaseFile(Model):
	size: int
	free: int
	changed: str
	journal_mode: str
	sqlite_version: str
	migrations: int
	latest_migration: int | None


class FileGroup(Model):
	size: int
	files: int


class Storage(Model):
	size: int
	files: int
	groups: dict[str, FileGroup]


class Backup(Model):
	name: str
	created: str
	size: int


class Disk(Model):
	free: int
	total: int


class DatabaseMetrics(Model):
	database: DatabaseFile
	storage: Storage
	tables: dict[str, int] = Field(description='Row counts')
	backups: list[Backup]
	disk: Disk


class SavedBackup(Model):
	name: str
	created: str
	size: int
	kind: Literal['zip', 'folder'] = Field(description='A zip, or a folder with grocy.db and storage/ (a copy saved before a restore or an import)')
	scheduled: bool = Field(description='Made by the schedule or Back up now, and pruned to the last N')


class BackupCloud(Model):
	type: Literal['gdrive', 'webdav']
	client_id: str | None = Field(None, description='Google Drive: the OAuth client ID')
	client_secret_set: bool | None = None
	connected: bool | None = Field(None, description='Google Drive: signed in, with a refresh token')
	account: str | None = Field(None, description='Google Drive: the account it signed in as')
	folder: str | None = Field(None, description='Google Drive: the folder backups go in')
	url: str | None = Field(None, description='WebDAV: the folder\'s address')
	username: str | None = None
	password_set: bool | None = None


class BackupCloudResult(Model):
	ok: bool
	target: str
	message: str | None = None
	removed: int | None = Field(None, description='Old backups trashed or deleted there')


class BackupStatus(Model):
	at: str = Field(description='When it started')
	ok: bool
	scheduled: bool = Field(description='Made by the schedule, not Back up now')
	message: str | None = Field(None, description='What went wrong')
	file: str | None = Field(None, description="Its name in the data folder's backups/")
	size: int | None = None
	files: int | None = Field(None, description='Pictures and files in it')
	seconds: float | None = None
	cloud: BackupCloudResult | None = None
	scheduled_at: str | None = Field(None, description='When the last scheduled one ran')


class BackupSchedule(Model):
	schedule: Literal['off', 'daily', 'weekly']
	at: str = Field(description='Time of day, HH:MM, server time')
	keep: int = Field(description='How many to keep, here and in the cloud')


class Backups(Model):
	settings: BackupSchedule
	next_run: str | None = Field(description='When the next scheduled one is due')
	status: BackupStatus | None = Field(description='How the last one went')
	cloud: BackupCloud | None = Field(description='Where they are copied to, secrets left out')
	saved: list[SavedBackup]


class BackupCloudChange(Model):
	type: Literal['none', 'gdrive', 'webdav'] = Field(description='none clears it')
	client_id: str | None = None
	client_secret: str | None = Field(None, description='Left out keeps the saved one')
	url: str | None = None
	username: str | None = None
	password: str | None = Field(None, description='Left out keeps the saved one')


class BackupChange(Model):
	schedule: Literal['off', 'daily', 'weekly'] | None = None
	at: str | None = Field(None, description='HH:MM')
	keep: int | None = Field(None, description='1 to 365')
	cloud: BackupCloudChange | None = Field(None, description='Left out keeps the saved target')


class BackupTest(Model):
	ok: bool
	message: str


class DriveCode(Model):
	user_code: str = Field(description='The code to enter at verification_url')
	verification_url: str
	expires_in: int = Field(description='Seconds')
	interval: int = Field(description='Seconds to wait between polls')


class DriveConnection(Model):
	state: Literal['pending', 'connected', 'denied', 'expired']
	interval: int | None = None
	account: str | None = None


class Restored(Model):
	restored: bool
	before_restore: str = Field(description="The copy of what was there before, in the data folder's backups/")
	files_restored: bool = Field(description='Whether the backup had pictures and files (if not, the ones there were kept)')
	migrations_applied: int
	counts: dict[str, int]
	notes: list[str]


class DbColumn(Model):
	name: str
	type: str | None
	pk: bool
	hidden: bool = Field(description='A secret: its values are hidden')


class DbObject(Model):
	name: str
	type: Literal['table', 'view']
	columns: list[DbColumn]
	rows: int | None = Field(None, description='Tables only')


class DbPage(Model):
	name: str
	type: Literal['table', 'view']
	columns: list[Any]
	rows: list[list[Any]]
	total: int
	limit: int
	offset: int
	ms: float


class Sql(Model):
	sql: str = Field(description='One read-only statement: SELECT, WITH or an informational PRAGMA')


class SqlResult(Model):
	columns: list[Any]
	rows: list[list[Any]]
	truncated: bool = Field(description='More than the first 1000 rows')
	ms: float


# ---------------------------------------------------------------- the whole spec

BASIL_PREFIXES = ('/api/basil/', '/api/admin/')
_PARAM = re.compile(r'\{[^}]*\}')


def _shape(path: str) -> str:
	"""A path with its parameters' names left out, to compare grocy's spec with this server's routes."""
	return _PARAM.sub('{}', path)


def _served(generated: dict) -> set[tuple[str, str]]:
	"""(METHOD, path shape) of every /api route this server answers for real, from FastAPI's own spec
	(the routes that only answer "not implemented" are left out of it)."""
	return {(method.upper(), _shape(path[len('/api'):])) for path, item in generated['paths'].items()
		if path.startswith('/api/') for method in item}


def build_spec(app) -> dict:
	"""The OpenAPI document for this server: grocy's spec, less the routes Basil doesn't serve and the
	entities it dropped, plus basil-server's own API from the models above."""
	from .config import VERSION

	out = copy.deepcopy(grocy_spec.spec())
	generated = app.openapi()
	served = _served(generated)

	# grocy's routes, where this server answers them
	for path in list(out['paths']):
		item = out['paths'][path]
		for method in [m for m in item if m in ('get', 'post', 'put', 'delete', 'patch')]:
			if (method.upper(), _shape(path)) not in served:
				del item[method]
		if not any(m in item for m in ('get', 'post', 'put', 'delete', 'patch')):
			del out['paths'][path]
	for name, schema in out['components']['schemas'].items():
		if name.startswith('ExposedEntity') or name == 'FileGroups':
			schema['enum'] = [e for e in schema['enum'] if e not in grocy_spec.DROPPED]
	_entity_enums(out['components']['schemas'])

	# Basil's own, from FastAPI
	for path, item in generated['paths'].items():
		if path.startswith(BASIL_PREFIXES):
			for op in item.values():
				op.get('responses', {}).pop('422', None)  # FastAPI's; this server answers 400 (Error)
				if 'parameters' in op:
					op['parameters'] = _one_each(op['parameters'])
			out['paths'][path[len('/api'):]] = item
	schemas = out['components']['schemas']
	for name, schema in generated.get('components', {}).get('schemas', {}).items():
		if name not in ('HTTPValidationError', 'ValidationError'):
			schemas[name] = schema
	out['paths']['/openapi/specification'] = {'get': {
		'tags': ['System'], 'summary': "This document: the server's whole API", 'security': [],
		'responses': {'200': {'description': 'An OpenAPI 3.1 document',
			'content': {'application/json': {'schema': {'type': 'object'}}}}}}}
	_, defs = models_json_schema([(m, 'validation') for m in _bodies.values()], ref_template=REF)
	schemas.update(defs.get('$defs', {}))

	out['info'] = {
		'title': 'Basil Server API',
		'version': VERSION,
		'description': (
			"basil-server speaks grocy's REST API, so grocy's clients work with it, plus Basil's own API under "
			'/basil and /admin. A client finds out which of Basil\'s features a server has from `server.features` '
			'in /system/info (grocy has no `server` object) and hides the rest.\n\n'
			'Authenticate with an API key in the GROCY-API-KEY header, or with a session token from '
			'POST /admin/login in BASIL-SESSION.'),
		'license': {'name': 'MIT', 'url': 'https://opensource.org/licenses/MIT'},
	}
	out['servers'] = [{'url': '{server}/api', 'variables': {'server': {
		'default': 'http://localhost:9283', 'description': "The Basil Server's address"}}}]
	out['components'].setdefault('securitySchemes', {})['SessionAuth'] = {
		'type': 'apiKey', 'in': 'header', 'name': 'BASIL-SESSION',
		'description': 'A token from POST /admin/login'}
	out['security'] = [{'ApiKeyAuth': []}, {'SessionAuth': []}]
	# Tags: grocy's that still have routes, then Basil's
	used = []
	for item in out['paths'].values():
		for op in item.values():
			for t in op.get('tags', []) if isinstance(op, dict) else []:
				if t not in used:
					used.append(t)
	described = [t for t in out.get('tags', []) if t['name'] in used]
	out['tags'] = described + [{'name': t} for t in used if t not in {d['name'] for d in described}]
	return out


def _one_each(params: list[dict]) -> list[dict]:
	"""A route's parameters, one per name and place. FastAPI lists the ones it reads from the function's
	arguments, then adds doc()'s params after them; where both name one, doc()'s says more, so it wins, in
	the place the first one had. OpenAPI forbids the same parameter twice."""
	kept: dict = {}
	for p in params:
		kept[(p.get('name'), p.get('in'))] = p
	return list(kept.values())


def _entity_enums(schemas: dict):
	"""The entity lists grocy's spec refers to but grocy only fills in when it serves the spec (its
	OpenApiController), worked out the same way here: the exposed entities less the ones that can't be listed,
	changed or deleted, and with every custom entity's userentity-<name> where its userfields are meant."""
	exposed = list(grocy_spec.exposed_entities())

	def less(name: str, without) -> dict:
		return {'type': 'string', 'enum': [e for e in exposed if e not in without],
			'description': f'An exposed entity, not one of {name}'}

	custom = {'type': 'string', 'pattern': '^userentity-.+', 'description': "A custom entity's userfields: userentity-<name>"}
	schemas['ExposedEntity_NotIncludingNotListable'] = less('ExposedEntityNoListing', grocy_spec.no_listing())
	schemas['ExposedEntity_NotIncludingNotEditable'] = less('ExposedEntityNoEdit', grocy_spec.no_edit())
	schemas['ExposedEntity_NotIncludingNotDeletable'] = less('ExposedEntityNoDelete', grocy_spec.no_delete())
	schemas['ExposedEntity_IncludingUserEntities'] = {'anyOf': [{'$ref': REF.format(model='ExposedEntity')}, custom]}
	schemas['ExposedEntity_IncludingUserEntities_NotIncludingNotEditable'] = {
		'anyOf': [{'$ref': REF.format(model='ExposedEntity_NotIncludingNotEditable')}, custom]}
