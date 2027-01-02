"""Users, their settings and permissions. Port of grocy's UsersService and User."""

from __future__ import annotations

import datetime as dt

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from ..db import Database
from ..errors import GrocyError, PermissionMissing
from . import auto_add, module_access, people_field

# PHP's password_hash(PASSWORD_ARGON2ID) defaults: memory 65536 KiB, time 4, threads 1.
# Hashes are interchangeable with grocy's in both directions.
_hasher = PasswordHasher(time_cost=4, memory_cost=65536, parallelism=1)


# edit_user's picture_file_name when the request leaves it out
KEEP = object()


def find_by_username(db: Database, username: str | None) -> dict | None:
	"""The user signing in as this name, capitals ignored. An exact match wins, so two
	accounts that differ only by case (from before this rule, or from grocy) both still work."""
	if not username:
		return None
	user = db.one('SELECT * FROM users WHERE username = ?', [username])
	if user is not None:
		return user
	rows = db.query('SELECT * FROM users WHERE username = ? COLLATE NOCASE', [username])
	return rows[0] if len(rows) == 1 else None


def _check_username_free(db: Database, username: str, user_id: int | None = None):
	"""Sign-in ignores capitals, so "Megan" and "megan" can't be two people."""
	taken = db.one('SELECT id, username FROM users WHERE username = ? COLLATE NOCASE AND id IS NOT ?',
		[username, user_id])
	if taken is not None:
		raise GrocyError(f'The username {taken["username"]} is already taken')


def hash_password(password: str) -> str:
	return _hasher.hash(password)


def verify_password(hashed: str | None, password: str) -> bool:
	if not hashed:
		return False
	try:
		return _hasher.verify(hashed, password)
	except (VerificationError, InvalidHashError):
		return False


class UsersService:
	def __init__(self, db: Database, config, user_id: int | None):
		self.db = db
		self.config = config
		self.user_id = user_id
		self._settings_cache: dict = {}

	# ------------------------------------------------------------------ settings

	def get_setting(self, key: str, user_id: int | None = None):
		user_id = self.user_id if user_id is None else user_id
		cache_key = (user_id, key)
		if key in auto_add.GROCY_KEYS:
			return auto_add.grocy_value(self.config, self.db, key)
		if cache_key in self._settings_cache:
			return self._settings_cache[cache_key]
		row = self.db.one('SELECT value FROM user_settings WHERE user_id = ? AND key = ?', [user_id, key])
		if row is not None:
			value = row['value']
		else:
			value = self.config.user_settings_defaults.get(key)
		self._settings_cache[cache_key] = value
		return value

	def get_settings(self, user_id: int | None = None) -> dict:
		user_id = self.user_id if user_id is None else user_id
		settings = dict(self.config.user_settings_defaults)
		for row in self.db.query('SELECT key, value FROM user_settings WHERE user_id = ?', [user_id]):
			settings[row['key']] = row['value']
		for key in auto_add.GROCY_KEYS:
			settings[key] = auto_add.grocy_value(self.config, self.db, key)
		return settings

	def set_setting(self, key: str, value, user_id: int | None = None):
		if key in auto_add.GROCY_KEYS:
			raise GrocyError(auto_add.MESSAGE)
		user_id = self.user_id if user_id is None else user_id
		self._settings_cache[(user_id, key)] = value
		if isinstance(value, bool):
			value = int(value)
		existing = self.db.one('SELECT id FROM user_settings WHERE user_id = ? AND key = ?', [user_id, key])
		if existing:
			self.db.update('user_settings', existing['id'], {
				'value': value,
				'row_updated_timestamp': dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
			})
		else:
			self.db.insert('user_settings', {'user_id': user_id, 'key': key, 'value': value})

	def delete_setting(self, key: str, user_id: int | None = None):
		if key in auto_add.GROCY_KEYS:
			raise GrocyError(auto_add.MESSAGE)
		user_id = self.user_id if user_id is None else user_id
		self._settings_cache.pop((user_id, key), None)
		self.db.execute('DELETE FROM user_settings WHERE user_id = ? AND key = ?', [user_id, key])

	def setting_bool(self, key: str) -> bool:
		v = self.get_setting(key)
		if isinstance(v, str):
			return v.strip().lower() not in ('', '0', 'false')
		return bool(v)

	# ------------------------------------------------------------------ permissions

	def _grocy_permission(self, permission: str, user_id: int) -> bool:
		return self.db.one(
			'SELECT 1 FROM user_permissions_resolved WHERE user_id = ? AND permission_name = ?',
			[user_id, permission],
		) is not None

	def is_admin(self, user_id: int | None = None) -> bool:
		return self._grocy_permission('ADMIN', self.user_id if user_id is None else user_id)

	def has_permission(self, permission: str, user_id: int | None = None) -> bool:
		"""grocy's permission check. Admins have every permission. A module's actions (STOCK_CONSUME and
		the rest) come from the user's module level (services/module_access.py); the rest, such as the
		USERS ones, from grocy's permissions as before."""
		user_id = self.user_id if user_id is None else user_id
		if self.is_admin(user_id):
			return True
		need = module_access.ACTIONS.get(permission)
		if need:
			return module_access.at_least(self.module_level(need[0], user_id), need[1])
		return self._grocy_permission(permission, user_id)

	def module_level(self, module: str, user_id: int | None = None) -> str:
		"""The user's level for a module: 'manage' for an admin."""
		user_id = self.user_id if user_id is None else user_id
		if self.is_admin(user_id):
			return 'manage'
		row = self.db.one('SELECT access FROM basil_module_access WHERE user_id = ? AND module = ?', [user_id, module])
		return row['access'] if row else module_access.DEFAULT

	def require_module(self, module: str, level: str):
		if not module_access.at_least(self.module_level(module), level):
			name = module_access.MODULE_NAMES.get(module)
			if name is None and module.startswith('entity:'):
				e = self.db.get('userentities', module.split(':', 1)[1])
				name = (e.get('caption') or e.get('name')) if e else 'that custom entity'
			doing = {'view': 'see', 'mine': 'change', 'edit': 'change', 'manage': 'set up'}.get(level, 'use')
			raise GrocyError(f"You don't have access to {doing} {name or module}", 403)

	def require_item(self, row: dict):
		"""Refuses with a 403 unless the user may change this custom entity item (a userobjects row): Edit on its
		entity, or Mine there and a people field names them on it (services/module_access.py)."""
		module = module_access.entity_module(row.get('userentity_id'))
		if self.module_level(module) == 'mine':
			if module_access.names_user(self.db, row, self.user_id):
				return
			raise GrocyError("You can only change your own items here: ones that name you", 403)
		self.require_module(module, 'edit')

	def require(self, permission: str):
		if not self.has_permission(permission):
			need = None if self.is_admin() else module_access.ACTIONS.get(permission)
			if need:
				self.require_module(*need)  # says which module, in words
			raise PermissionMissing(permission)

	# ------------------------------------------------------------------ users

	def create_user(self, username: str, first_name, last_name, password: str, picture_file_name=None) -> int:
		if not username:
			raise GrocyError('A username is required')
		if not password:
			raise GrocyError('A password is required')
		_check_username_free(self.db, username)
		user_id = self.db.insert('users', {
			'username': username,
			'first_name': first_name,
			'last_name': last_name,
			'password': hash_password(password),
			'picture_file_name': picture_file_name,
		})
		names = self.config['DEFAULT_PERMISSIONS']
		if names:
			marks = ','.join('?' for _ in names)
			for perm in self.db.query(f'SELECT id FROM permission_hierarchy WHERE name IN ({marks})', list(names)):
				self.db.insert('user_permissions', {'user_id': user_id, 'permission_id': perm['id']})
		return user_id

	def edit_user(self, user_id: int, username, first_name, last_name, password=None, picture_file_name=KEEP):
		"""picture_file_name left out (KEEP) keeps the photo: a password change doesn't drop it. None clears it."""
		if self.db.get('users', user_id) is None:
			raise GrocyError('User does not exist')
		if username:
			_check_username_free(self.db, username, user_id)
		data = {
			'username': username,
			'first_name': first_name,
			'last_name': last_name,
		}
		if picture_file_name is not KEEP:
			data['picture_file_name'] = picture_file_name
		if password:
			data['password'] = hash_password(password)
		self.db.update('users', user_id, data)

	def delete_user(self, user_id: int):
		if user_id == self.user_id:
			raise GrocyError("You can't delete yourself")
		self.db.delete('users', user_id)
		# Their keys and sessions could no longer sign anyone in; don't leave them lying around
		self.db.execute('DELETE FROM api_keys WHERE user_id = ?', [user_id])
		self.db.execute('DELETE FROM sessions WHERE user_id = ?', [user_id])
		people_field.forget_user(self.db, user_id)  # nor in any people field

	def set_password(self, user_id: int, password: str):
		self.db.update('users', user_id, {'password': hash_password(password)})
