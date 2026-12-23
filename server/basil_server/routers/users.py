"""/users, /user and /user/settings. Port of grocy's UsersApiController."""

from __future__ import annotations

import base64

from fastapi import APIRouter, Depends, Request, Response

from ..context import Ctx
from ..deps import get_ctx, json_body
from ..query import filtered, query_list
from ..services import module_access
from ..services.users import KEEP

router = APIRouter()


def _password(body: dict):
	if body.get('password_base64') is not None:
		return base64.b64decode(body['password_base64']).decode('utf-8')
	return body.get('password')


@router.get('/users')
def get_users(request: Request, ctx: Ctx = Depends(get_ctx)):
	"""The household's people: service accounts (a device or integration, migration 9026) are left out, so
	no app offers them as someone to assign, log for or act as. ?include_service=1 lists them too (the
	admin page's Users), and needs USERS_READ.

	Anyone signed in can list the people: a People field, a chore's assignee and Chores by person need
	them, and Basil's module levels never give a user grocy's USERS_READ (sabourinj/Basil#13). users_dto
	holds only names, never a password or key."""
	if request.query_params.get('include_service') in ('1', 'true'):
		ctx.require('USERS_READ')
		return filtered(ctx.db, 'users_dto', query_list(request.query_params))
	return filtered(ctx.db, 'users_dto', query_list(request.query_params),
		'id NOT IN (SELECT id FROM users WHERE service = 1)')


@router.post('/users', status_code=204)
def create_user(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('USERS_CREATE')
	with ctx.db.transaction():
		ctx.users.create_user(body.get('username'), body.get('first_name'), body.get('last_name'), _password(body),
			body.get('picture_file_name'))
	return Response(status_code=204)


@router.put('/users/{user_id}', status_code=204)
def edit_user(user_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('USERS_EDIT_SELF' if user_id == ctx.user_id else 'USERS_EDIT')
	with ctx.db.transaction():
		ctx.users.edit_user(user_id, body.get('username'), body.get('first_name'), body.get('last_name'), _password(body),
			body['picture_file_name'] if 'picture_file_name' in body else KEEP)
	return Response(status_code=204)


@router.delete('/users/{user_id}', status_code=204)
def delete_user(user_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('USERS_EDIT')
	with ctx.db.transaction():
		ctx.users.delete_user(user_id)
	return Response(status_code=204)


@router.get('/users/{user_id}/permissions')
def list_permissions(user_id: int, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return ctx.db.query('SELECT * FROM user_permissions WHERE user_id = ?', [user_id])


@router.post('/users/{user_id}/permissions', status_code=204)
def add_permission(user_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	with ctx.db.transaction():
		ctx.db.insert('user_permissions', {'user_id': user_id, 'permission_id': body.get('permission_id')})
		module_access.sync_from_grocy(ctx.db, user_id)
	return Response(status_code=204)


@router.put('/users/{user_id}/permissions', status_code=204)
def set_permissions(user_id: int, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	with ctx.db.transaction():
		ctx.db.execute('DELETE FROM user_permissions WHERE user_id = ?', [user_id])
		for perm_id in body.get('permissions') or []:
			ctx.db.insert('user_permissions', {'user_id': user_id, 'permission_id': perm_id})
		# grocy's permissions set the user's module levels, as Import from Grocy does
		module_access.sync_from_grocy(ctx.db, user_id)
	return Response(status_code=204)


@router.get('/user')
def current_user(ctx: Ctx = Depends(get_ctx)):
	# grocy returns a list holding the one user
	return ctx.db.query('SELECT * FROM users_dto WHERE id = ?', [ctx.user_id])


@router.get('/user/settings')
def get_settings(ctx: Ctx = Depends(get_ctx)):
	return ctx.users.get_settings()


@router.get('/user/settings/{key}')
def get_setting(key: str, ctx: Ctx = Depends(get_ctx)):
	return {'value': ctx.users.get_setting(key)}


@router.put('/user/settings/{key}', status_code=204)
def set_setting(key: str, body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	with ctx.db.transaction():
		ctx.users.set_setting(key, body.get('value'))
	return Response(status_code=204)


@router.delete('/user/settings/{key}', status_code=204)
def delete_setting(key: str, ctx: Ctx = Depends(get_ctx)):
	with ctx.db.transaction():
		ctx.users.delete_setting(key)
	return Response(status_code=204)
