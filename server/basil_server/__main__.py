"""Command line: run the server and manage API keys and users.

	python -m basil_server serve [--host 0.0.0.0] [--port 9283]
	                             [--ssl-certfile fullchain.pem --ssl-keyfile privkey.pem [--https-port 9443]]
	python -m basil_server keys list
	python -m basil_server keys create [--user admin] [--description "Basil Web"]
	python -m basil_server keys revoke <id>
	python -m basil_server users list
	python -m basil_server users create <username>             (asks for the password)
	python -m basil_server users password <username>            (asks for the new password)
	python -m basil_server migrate

The data folder comes from --data or BASIL_DATA_DIR (default ./data).
"""

from __future__ import annotations

import argparse
import getpass
import logging
import sys

from .config import Config
from .context import Ctx
from .db import Database, migrate
from .services import apikeys
from .services.users import find_by_username


def _db(config: Config) -> Database:
	migrate(config)
	return Database(config.db_path)


def _user(db: Database, name_or_id: str | None) -> dict:
	if name_or_id is None:
		user = db.one('SELECT * FROM users ORDER BY id LIMIT 1')
	elif name_or_id.isdigit():
		user = db.get('users', int(name_or_id))
	else:
		user = find_by_username(db, name_or_id)
	if user is None:
		sys.exit(f'No such user: {name_or_id}')
	return user


def _ask_password() -> str:
	first = getpass.getpass('Password: ')
	if first != getpass.getpass('Again: '):
		sys.exit('The passwords do not match')
	if not first:
		sys.exit('The password cannot be empty')
	return first


def main(argv=None):
	parser = argparse.ArgumentParser(prog='basil-server', description='A grocy-compatible API server.')
	parser.add_argument('--data', help='Data folder (default: $BASIL_DATA_DIR or ./data)')
	sub = parser.add_subparsers(dest='command', required=True)

	serve = sub.add_parser('serve', help='Run the API server')
	serve.add_argument('--host', default='0.0.0.0')
	serve.add_argument('--port', type=int, default=9283, help='HTTP port (default 9283)')
	serve.add_argument('--ssl-certfile', help="Certificate chain for HTTPS, e.g. Let's Encrypt's fullchain.pem "
		'(default: $BASIL_SSL_CERTFILE)')
	serve.add_argument('--ssl-keyfile', help="Its private key, e.g. privkey.pem (default: $BASIL_SSL_KEYFILE)")
	serve.add_argument('--https-port', type=int, help='HTTPS port (default: $BASIL_HTTPS_PORT or 9443)')

	sub.add_parser('migrate', help='Create or update the database')

	keys = sub.add_parser('keys', help='Manage API keys').add_subparsers(dest='action', required=True)
	keys.add_parser('list')
	kc = keys.add_parser('create')
	kc.add_argument('--user', help='Username or id (default: the first user)')
	kc.add_argument('--description', default=None)
	kr = keys.add_parser('revoke')
	kr.add_argument('id', type=int)

	users = sub.add_parser('users', help='Manage users').add_subparsers(dest='action', required=True)
	users.add_parser('list')
	uc = users.add_parser('create')
	uc.add_argument('username')
	uc.add_argument('--first-name')
	uc.add_argument('--last-name')
	up = users.add_parser('password')
	up.add_argument('username')

	args = parser.parse_args(argv)
	config = Config(args.data)
	logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')

	if args.command == 'serve':
		from .app import create_app
		from .serving import run, tls_from_config
		from .services import backups, school_menus
		tls = tls_from_config(args.ssl_certfile or config.ssl_certfile, args.ssl_keyfile or config.ssl_keyfile)
		app = create_app(config)
		school_menus.start(config)
		backups.start(config)
		run(app, args.host, args.port, args.https_port or config.https_port, tls)
		return

	if args.command == 'migrate':
		print(f'Applied {migrate(config)} migrations to {config.db_path}')
		return

	db = _db(config)
	try:
		if args.command == 'keys':
			if args.action == 'list':
				rows = apikeys.list_keys(db)
				if not rows:
					print('No API keys')
				for r in rows:
					print(f"{r['id']:>4}  {r['api_key_preview']:<8} {r['username'] or '?':<14} {r['key_type']:<10} "
						f"last used {r['last_used'] or 'never':<20} {r['description'] or ''}")
			elif args.action == 'create':
				user = _user(db, args.user)
				row = apikeys.create_key(db, user['id'], args.description)
				print(f"Created key {row['id']} for {user['username']}:\n{row['api_key']}")
			elif args.action == 'revoke':
				print('Revoked' if apikeys.revoke_key(db, args.id) else f'No API key with id {args.id}')

		elif args.command == 'users':
			if args.action == 'list':
				for u in db.query('SELECT * FROM users_dto ORDER BY id'):
					print(f"{u['id']:>4}  {u['username']:<20} {u.get('display_name') or ''}")
			else:
				ctx = Ctx(db=db, config=config, user=_user(db, None))
				if args.action == 'create':
					user_id = ctx.users.create_user(args.username, args.first_name, args.last_name, _ask_password())
					print(f'Created user {args.username} (id {user_id}) with permissions {config["DEFAULT_PERMISSIONS"]}')
				elif args.action == 'password':
					user = _user(db, args.username)
					ctx.users.set_password(user['id'], _ask_password())
					print(f"Changed the password of {user['username']}")
	finally:
		db.close()


if __name__ == '__main__':
	main()
