from __future__ import annotations

from dataclasses import dataclass, field

from .config import Config
from .db import Database
from .services.users import UsersService


@dataclass
class Ctx:
	"""What one authenticated request works with."""

	db: Database
	config: Config
	user: dict
	auth: str = 'key'  # how the caller signed in: key, session, ingress or disabled
	acting_by: dict | None = None  # the admin acting as `user` (BASIL-ACT-AS), if one is
	key: str | None = field(default=None, repr=False)  # the API key it signed in with, if it did
	users: UsersService = field(init=False)

	def __post_init__(self):
		self.users = UsersService(self.db, self.config, self.user['id'])
		self.db.set_user_setting_resolver(self.users.get_setting)
		# Who adds the rows Activity reads, and how they're connected, worked out once the first is added
		known = []

		def origin():
			if not known:
				from .services.product_review import via
				known.append((self.user_id, via(self)))
			return known[0]
		self.db.origin = origin

	@property
	def user_id(self) -> int:
		return self.user['id']

	def require(self, permission: str):
		self.users.require(permission)

	def require_module(self, module: str, level: str):
		"""Refuses with a 403 unless the user has at least `level` on `module` (services/module_access.py)."""
		self.users.require_module(module, level)
