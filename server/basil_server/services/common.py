"""Small helpers shared by the services, matching PHP semantics where grocy relies on them."""

from __future__ import annotations

import datetime as dt
import re

EPSILON = 1e-9


def today() -> str:
	return dt.date.today().isoformat()


def now() -> str:
	return dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def days_from_today(days: int) -> str:
	return (dt.date.today() + dt.timedelta(days=int(days))).isoformat()


def is_iso_date(value) -> bool:
	if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
		return False
	try:
		dt.date.fromisoformat(value)
		return True
	except ValueError:
		return False


def is_iso_datetime(value) -> bool:
	if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}', value):
		return False
	try:
		dt.datetime.strptime(value, '%Y-%m-%d %H:%M:%S')
		return True
	except ValueError:
		return False


def is_numeric(value) -> bool:
	"""PHP is_numeric(): numbers and numeric strings (not bools)."""
	if isinstance(value, bool):
		return False
	if isinstance(value, (int, float)):
		return True
	if isinstance(value, str):
		try:
			float(value.strip())
			return value.strip() != ''
		except ValueError:
			return False
	return False


def php_bool(value) -> bool:
	"""PHP boolval(): "" and "0" are false, any other string is true."""
	if isinstance(value, str):
		return value not in ('', '0')
	return bool(value)


def filter_bool(value) -> bool:
	"""PHP filter_var(FILTER_VALIDATE_BOOLEAN)."""
	if isinstance(value, bool):
		return value
	if isinstance(value, (int, float)):
		return value == 1
	if isinstance(value, str):
		return value.strip().lower() in ('1', 'true', 'on', 'yes')
	return False


def empty(value) -> bool:
	"""PHP empty()."""
	return value is None or value is False or value == 0 or value == '' or value == '0' or value == [] or value == {}

