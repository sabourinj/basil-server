"""Server configuration.

Settings use grocy's names (without the GROCY_ prefix) so that /api/system/config looks
like grocy's. Each one can be overridden with an environment variable of the same name
with the prefix, e.g. GROCY_CURRENCY=EUR, the same way grocy's Docker images work.
"""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath

VERSION = '0.11.1'
# What /api/system/info reports as grocy_version. Clients use it to check compatibility,
# so it names the grocy release whose API this server follows.
GROCY_API_VERSION = {'Version': '4.7.1', 'ReleaseDate': '2026-09-04'}

# What the server says it is to Open Food Facts and the other catalogs, which ask apps for
# "AppName/Version (ContactEmail)". The admin's contact email goes in place of the link when set
# (Config.off_user_agent); only Open Food Facts gets that one.
DEFAULT_USER_AGENT = f'Basil/{VERSION} (+https://github.com/sabourinj/Basil)'

DEFAULT_SETTINGS: dict = {
	'MODE': 'production',
	'DEFAULT_LOCALE': 'en',
	'CALENDAR_FIRST_DAY_OF_WEEK': '',
	'CALENDAR_SHOW_WEEK_OF_YEAR': True,
	'MEAL_PLAN_FIRST_DAY_OF_WEEK': '',
	'CURRENCY': 'USD',
	'ENERGY_UNIT': 'kcal',
	'BASE_PATH': '',
	'BASE_URL': '/',
	'STOCK_BARCODE_LOOKUP_PLUGIN': 'OpenFoodFactsBarcodeLookupPlugin',
	'DISABLE_URL_REWRITING': False,
	'ENTRY_PAGE': 'stock',
	'DISABLE_AUTH': False,
	# grocy gives new users ADMIN. Basil doesn't: they start at each module's default level
	# (services/module_access.py), and an admin makes someone an admin on the Users card.
	'DEFAULT_PERMISSIONS': [],
	'GROCYCODE_TYPE': '2D',
	'LABEL_PRINTER_WEBHOOK': '',
	'LABEL_PRINTER_RUN_SERVER': True,
	'LABEL_PRINTER_PARAMS': {'font_family': 'Source Sans Pro (Regular)'},
	'LABEL_PRINTER_HOOK_JSON': True,
	'TPRINTER_IS_NETWORK_PRINTER': False,
	'TPRINTER_PRINT_QUANTITY_NAME': True,
	'TPRINTER_PRINT_NOTES': True,
	'TPRINTER_IP': '127.0.0.1',
	'TPRINTER_PORT': 9100,
	'TPRINTER_CONNECTOR': '/dev/usb/lp0',
	'FEATURE_FLAG_STOCK': True,
	'FEATURE_FLAG_SHOPPINGLIST': True,
	'FEATURE_FLAG_RECIPES': True,
	'FEATURE_FLAG_CHORES': True,
	# Basil has no equipment or batteries: custom entities and chores replace them (migration 9014). No tasks
	# either: chores do their job (migration 9019). Always off, so apps that know grocy hide them.
	'FEATURE_FLAG_TASKS': False,
	'FEATURE_FLAG_BATTERIES': False,
	'FEATURE_FLAG_EQUIPMENT': False,
	'FEATURE_FLAG_CALENDAR': False,  # No calendar endpoints in this server yet
	'FEATURE_FLAG_LABEL_PRINTER': False,
	'FEATURE_FLAG_STOCK_PRICE_TRACKING': True,
	'FEATURE_FLAG_STOCK_LOCATION_TRACKING': True,
	'FEATURE_FLAG_STOCK_BEST_BEFORE_DATE_TRACKING': True,
	'FEATURE_FLAG_STOCK_PRODUCT_OPENED_TRACKING': True,
	'FEATURE_FLAG_STOCK_PRODUCT_FREEZING': True,
	'FEATURE_FLAG_STOCK_BEST_BEFORE_DATE_FIELD_NUMBER_PAD': True,
	'FEATURE_FLAG_SHOPPINGLIST_MULTIPLE_LISTS': True,
	'FEATURE_FLAG_RECIPES_MEALPLAN': True,
	'FEATURE_FLAG_CHORES_ASSIGNMENTS': True,
	'FEATURE_FLAG_THERMAL_PRINTER': False,
	'FEATURE_FLAG_DISABLE_BROWSER_BARCODE_CAMERA_SCANNING': False,
	'FEATURE_FLAG_AUTO_TORCH_ON_WITH_CAMERA': True,
}

# grocy settings the admin page can change (see effective_settings)
ADMIN_PAGE_SETTINGS = ('LABEL_PRINTER_WEBHOOK', 'FEATURE_FLAG_LABEL_PRINTER')

DEFAULT_USER_SETTINGS: dict = {
	'night_mode': 'follow-system',
	'auto_night_mode_enabled': False,
	'auto_night_mode_time_range_from': '20:00',
	'auto_night_mode_time_range_to': '07:00',
	'auto_night_mode_time_range_goes_over_midnight': True,
	'night_mode_enabled_internal': False,
	'auto_reload_on_db_change': False,
	'show_clock_in_header': False,
	'keep_screen_on': False,
	'keep_screen_on_when_fullscreen_card': False,
	'product_presets_location_id': -1,
	'product_presets_product_group_id': -1,
	'product_presets_qu_id': -1,
	'product_presets_default_due_days': 0,
	'product_presets_treat_opened_as_out_of_stock': True,
	'product_presets_default_stock_label_type': 0,
	'product_presets_default_due_type': 1,
	'stock_decimal_places_amounts': 4,
	'stock_decimal_places_prices_input': 2,
	'stock_decimal_places_prices_display': 2,
	'stock_auto_decimal_separator_prices': False,
	'stock_due_soon_days': 5,
	'stock_default_purchase_amount': 0,
	'stock_default_consume_amount': 1,
	'stock_default_consume_amount_use_quick_consume_amount': False,
	'scan_mode_consume_enabled': False,
	'scan_mode_purchase_enabled': False,
	'show_icon_on_stock_overview_page_when_product_is_on_shopping_list': True,
	'stock_overview_show_all_out_of_stock_products': False,
	'show_purchased_date_on_purchase': False,
	'show_warning_on_purchase_when_due_date_is_earlier_than_next': True,
	'shopping_list_to_stock_workflow_auto_submit_when_prefilled': False,
	'shopping_list_show_calendar': False,
	'shopping_list_round_up': False,
	'shopping_list_auto_add_below_min_stock_amount': False,
	'shopping_list_auto_add_below_min_stock_amount_list_id': 1,
	'shopping_list_print_show_header': True,
	'shopping_list_print_group_by_product_group': True,
	'shopping_list_print_layout_type': 'table',
	'recipe_ingredients_group_by_product_group': False,
	'recipes_show_list_side_by_side': True,
	'recipes_show_ingredient_checkbox': False,
	'chores_due_soon_days': 5,
	'chores_overview_swap_tracking_buttons': False,
	'calendar_color_products': '#007bff',
	'calendar_color_chores': '#ffc107',
	'calendar_color_meal_plan': '#6c757d',
}


def _coerce(raw: str, default):
	if isinstance(default, bool):
		return raw.strip().lower() in ('1', 'true', 'yes', 'on')
	if isinstance(default, int):
		return int(raw)
	if isinstance(default, list):
		raw = raw.strip()
		return json.loads(raw) if raw.startswith('[') else [p.strip() for p in raw.split(',') if p.strip()]
	if isinstance(default, dict):
		return json.loads(raw)
	return raw


class Config:
	def __init__(self, data_dir: str | os.PathLike | None = None, overrides: dict | None = None):
		self.data_dir = Path(data_dir or os.environ.get('BASIL_DATA_DIR', './data')).resolve()
		self.settings = dict(DEFAULT_SETTINGS)

		# Optional data/config.json: {"CURRENCY": "EUR", ...}
		config_file = self.data_dir / 'config.json'
		if config_file.exists():
			self.settings.update(json.loads(config_file.read_text()))

		# Home Assistant add-on options (/data/options.json)
		options_file = os.environ.get('BASIL_OPTIONS_FILE')
		if options_file and Path(options_file).exists():
			options = json.loads(Path(options_file).read_text())
			if options.get('currency'):
				self.settings['CURRENCY'] = options['currency']
			if options.get('locale'):
				self.settings['DEFAULT_LOCALE'] = options['locale']
			if options.get('settings'):
				self.settings.update(json.loads(options['settings']) if isinstance(options['settings'], str) else options['settings'])
			# Home Assistant keeps certificates (e.g. from its Let's Encrypt app) in /ssl: always the add-on's
			# Linux path, so joined with forward slashes wherever this runs
			if options.get('ssl'):
				ssl_dir = PurePosixPath(os.environ.get('BASIL_SSL_DIR', '/ssl'))
				os.environ.setdefault('BASIL_SSL_CERTFILE', str(ssl_dir / (options.get('certfile') or 'fullchain.pem')))
				os.environ.setdefault('BASIL_SSL_KEYFILE', str(ssl_dir / (options.get('keyfile') or 'privkey.pem')))

		for key, default in DEFAULT_SETTINGS.items():
			env = os.environ.get('GROCY_' + key)
			if env is not None:
				self.settings[key] = _coerce(env, default)

		if overrides:
			self.settings.update(overrides)
		# Not features of this server, whatever a config or the environment says
		self.settings.update({'FEATURE_FLAG_BATTERIES': False, 'FEATURE_FLAG_EQUIPMENT': False, 'FEATURE_FLAG_TASKS': False})

		self.user_settings_defaults = dict(DEFAULT_USER_SETTINGS)

	def __getitem__(self, key):
		if key in ADMIN_PAGE_SETTINGS:
			return self.effective_settings([key])[key]
		return self.settings[key]

	def effective_settings(self, keys=None) -> dict:
		"""The settings with what the admin page set on top: a label printer webhook set there wins over
		LABEL_PRINTER_WEBHOOK and turns FEATURE_FLAG_LABEL_PRINTER on. What /api/system/config shows."""
		settings = dict(self.settings) if keys is None else {k: self.settings[k] for k in keys}
		webhook = (self.server_settings().get('label_printer_webhook') or '').strip()
		if webhook:
			settings.update({'LABEL_PRINTER_WEBHOOK': webhook, 'FEATURE_FLAG_LABEL_PRINTER': True})
		return {k: v for k, v in settings.items() if keys is None or k in keys}

	@property
	def db_path(self) -> Path:
		return self.data_dir / 'grocy.db'

	# HTTPS (see serving.py): certificate and key files, e.g. Let's Encrypt's fullchain.pem and privkey.pem
	@property
	def ssl_certfile(self) -> str | None:
		return os.environ.get('BASIL_SSL_CERTFILE') or None

	@property
	def ssl_keyfile(self) -> str | None:
		return os.environ.get('BASIL_SSL_KEYFILE') or None

	@property
	def https_port(self) -> int:
		return int(os.environ.get('BASIL_HTTPS_PORT') or 9443)

	# Settings changed from the admin page, kept beside the database (grocy's schema has no place for them)
	@property
	def server_settings_path(self) -> Path:
		return self.data_dir / 'basil-settings.json'

	def server_settings(self) -> dict:
		try:
			return json.loads(self.server_settings_path.read_text())
		except (OSError, ValueError):
			return {}

	def save_server_settings(self, values: dict):
		settings = {**self.server_settings(), **values}
		settings = {k: v for k, v in settings.items() if v not in (None, '')}
		self.data_dir.mkdir(parents=True, exist_ok=True)
		tmp = self.server_settings_path.with_suffix('.tmp')
		tmp.write_text(json.dumps(settings, indent=2) + '\n')
		os.replace(tmp, self.server_settings_path)

	@property
	def public_url(self) -> str | None:
		"""The address clients reach the server at from outside, e.g. through Cloudflare. QR codes use it."""
		return self.server_settings().get('public_url') or os.environ.get('BASIL_PUBLIC_URL') or None

	@property
	def gemini_key_source(self) -> str | None:
		"""Where the Gemini API key comes from: 'settings' (the admin page), 'environment', or None."""
		if self.server_settings().get('gemini_api_key'):
			return 'settings'
		if os.environ.get('BASIL_GEMINI_API_KEY', '').strip():
			return 'environment'
		return None

	@property
	def gemini_api_key(self) -> str | None:
		"""The key /api/basil/gemini adds to requests it passes on to Google. Never sent to clients."""
		return self.server_settings().get('gemini_api_key') or os.environ.get('BASIL_GEMINI_API_KEY', '').strip() or None

	# Open Food Facts (services/off_contribute.py): one account per server, which the admin makes on OFF. Its
	# password stays here: it is never returned, logged or sent to a client.
	@property
	def off_account_source(self) -> str | None:
		"""Where the account comes from: 'settings' (the admin page), 'environment', or None."""
		if self.server_settings().get('off_user_id'):
			return 'settings'
		if os.environ.get('BASIL_OFF_USER_ID', '').strip():
			return 'environment'
		return None

	@property
	def off_account(self) -> tuple[str, str] | None:
		"""(user id, password) of the server's Open Food Facts account, or None without both."""
		settings = self.server_settings()
		if settings.get('off_user_id'):
			user, password = settings.get('off_user_id'), settings.get('off_password')
		else:
			user = os.environ.get('BASIL_OFF_USER_ID', '').strip()
			password = os.environ.get('BASIL_OFF_PASSWORD', '')
		return (user, password) if user and password else None

	@property
	def off_contact_email(self) -> str | None:
		return self.server_settings().get('off_contact_email') or os.environ.get('BASIL_OFF_CONTACT_EMAIL', '').strip() or None

	@property
	def off_staging(self) -> bool:
		"""Send contributions to OFF's staging server (world.openfoodfacts.net) instead, to try it out."""
		saved = self.server_settings().get('off_staging')
		if saved is not None:
			return saved is True
		return os.environ.get('BASIL_OFF_STAGING', '').strip().lower() in ('1', 'true', 'yes', 'on')

	@property
	def off_user_agent(self) -> str:
		"""The User-Agent of every call to Open Food Facts, reads included: Basil/<version> (<contact email>)."""
		email = self.off_contact_email
		return f'Basil/{VERSION} ({email})' if email else DEFAULT_USER_AGENT

	@property
	def tmdb_key_source(self) -> str | None:
		"""Where the TMDB API key comes from: 'settings' (the admin page or basil-settings.json), 'environment', or None."""
		if self.server_settings().get('tmdb_api_key'):
			return 'settings'
		if os.environ.get('BASIL_TMDB_API_KEY', '').strip():
			return 'environment'
		return None

	@property
	def tmdb_api_key(self) -> str | None:
		"""The key the movies lookup sends to TMDB (services/field_lookup.py). Never sent to clients."""
		return self.server_settings().get('tmdb_api_key') or os.environ.get('BASIL_TMDB_API_KEY', '').strip() or None

	@property
	def storage_path(self) -> Path:
		return self.data_dir / 'storage'
