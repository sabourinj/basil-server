"""Backups, for the admin page's Database card (services/backups.py, backup_targets.py). All ADMIN.

	GET    /api/admin/backups                 the schedule, when the next one is due, how the last one went, the
	                                          cloud target (without its secrets) and the backups saved here
	PUT    /api/admin/backups                 {"schedule": "off|daily|weekly", "at": "03:00", "keep": 7,
	                                           "cloud": {"type": "none|gdrive|webdav", ...}}: any may be left out;
	                                          a left-out secret keeps the saved one
	POST   /api/admin/backups/run             back up now: save one here (and copy it to the cloud target)
	POST   /api/admin/backups/test            check the cloud target can be reached and written to
	POST   /api/admin/backups/gdrive/connect  start Google's sign-in: a code to enter at google.com/device
	POST   /api/admin/backups/gdrive/poll     whether that sign-in is done: pending, connected, denied or expired
	GET    /api/admin/backups/export          download a backup of everything now, as a zip
	POST   /api/admin/backups/restore         a backup's zip (or a grocy.db) as the body: replace everything with it
	GET    /api/admin/backups/saved/{name}    download a saved backup (a folder comes zipped)
	POST   /api/admin/backups/saved/{name}/restore  replace everything with a saved backup
	DELETE /api/admin/backups/saved/{name}    delete a saved backup
"""

from __future__ import annotations

import shutil

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
from starlette.concurrency import run_in_threadpool

from ..apidoc import Backups, BackupChange, BackupStatus, BackupTest, DriveCode, DriveConnection, Restored, doc
from ..context import Ctx
from ..deps import SESSION_HEADER, get_ctx, json_body
from ..errors import GrocyError
from ..services import backup_targets, backups

router = APIRouter(prefix='/admin/backups')

ZIP = 'application/zip'


def _zip_response(path, name: str, temporary: bool) -> FileResponse:
	return FileResponse(path, media_type=ZIP, filename=name, headers={'Cache-Control': 'no-store'},
		background=BackgroundTask(path.unlink, missing_ok=True) if temporary else None)


@router.get('', **doc(Backups, tag='Backups', summary='The schedule, the last backup, the cloud target and the saved backups (ADMIN)', errors=(401, 403)))
def get_backups(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	sched = backups.schedule(ctx.config)
	status = backups.status(ctx.config)
	due = backups.next_run(sched, status)
	return {
		'settings': {k: sched[k] for k in ('schedule', 'at', 'keep')},
		'next_run': due.strftime('%Y-%m-%d %H:%M:%S') if due else None,
		'status': status,
		'cloud': backup_targets.public(ctx.config),
		'saved': backups.saved(ctx.config),
	}


@router.put('', **doc(None, body=BackupChange, status=204, tag='Backups', summary='Set the schedule, how many to keep, and the cloud target (ADMIN)'))
def save_backups(body: dict = Depends(json_body), ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	changes = {'backup': backups.clean_schedule(body, backups.schedule(ctx.config))}
	if 'cloud' in body:
		if body['cloud'] is not None and not isinstance(body['cloud'], dict):
			raise GrocyError('cloud must be an object')
		changes['backup_cloud'] = backup_targets.clean(body['cloud'], backup_targets.raw(ctx.config))
	ctx.config.save_server_settings(changes)
	backups.wake()
	return Response(status_code=204)


@router.post('/run', **doc(BackupStatus, tag='Backups', summary='Back up now, here and to the cloud target (ADMIN)', errors=(401, 403, 409)))
def run_backup(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return backups.run(ctx.config)


@router.post('/test', **doc(BackupTest, tag='Backups', summary='Check the cloud target can be reached (ADMIN)', errors=(400, 401, 403, 502)))
def test_target(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	saved = backup_targets.raw(ctx.config)
	if saved is None:
		raise GrocyError('No cloud target is set')
	target = backup_targets.from_settings(ctx.config)
	if target is None:
		raise GrocyError('Connect Google Drive first')
	return {'ok': True, 'message': target.test()}


@router.post('/gdrive/connect', **doc(DriveCode, tag='Backups', summary="Start Google's sign-in: a code to enter at google.com/device (ADMIN)", errors=(400, 401, 403, 502)))
def gdrive_connect(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return backup_targets.gdrive_connect(ctx.config)


@router.post('/gdrive/poll', **doc(DriveConnection, tag='Backups', summary="Whether Google's sign-in is done (ADMIN)", errors=(400, 401, 403, 502)))
def gdrive_poll(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return backup_targets.gdrive_poll(ctx.config)


@router.get('/export', **doc(None, media=ZIP, tag='Backups', summary='Download a backup of the database and files, as a zip (ADMIN)', errors=(401, 403)))
def export(ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	path = backups.export(ctx.config)
	return _zip_response(path, f'basil-backup-{backups._stamp()}.zip', True)


def _restore(ctx: Ctx, request: Request, source) -> dict:
	token = request.headers.get(SESSION_HEADER) if ctx.auth == 'session' else None
	return backups.restore(ctx.config, source, username=ctx.user.get('username'), token=token)


@router.post('/restore', **doc(Restored, raw_body='application/octet-stream', tag='Backups',
	summary='Replace everything with a backup: its zip, or a grocy.db, as the body (ADMIN)', errors=(400, 401, 403, 409)))
async def restore_upload(request: Request, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	upload = backups.upload_file(ctx.config)
	try:
		size = 0
		with open(upload, 'wb') as f:
			async for chunk in request.stream():
				f.write(chunk)
				size += len(chunk)
		if not size:
			raise GrocyError('Send the backup file as the body')
		return await run_in_threadpool(_restore, ctx, request, upload)
	finally:
		upload.unlink(missing_ok=True)


@router.get('/saved/{name}', **doc(None, media=ZIP, tag='Backups', summary='Download a saved backup (ADMIN)', errors=(401, 403, 404)))
def download_saved(name: str, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	path, temporary = backups.download(ctx.config, name)
	return _zip_response(path, name if name.endswith('.zip') else name + '.zip', temporary)


@router.post('/saved/{name}/restore', **doc(Restored, tag='Backups', summary='Replace everything with a saved backup (ADMIN)', errors=(400, 401, 403, 404, 409)))
def restore_saved(name: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	return _restore(ctx, request, backups.saved_path(ctx.config, name))


@router.delete('/saved/{name}', **doc(None, status=204, tag='Backups', summary='Delete a saved backup (ADMIN)', errors=(401, 403, 404)))
def delete_saved(name: str, ctx: Ctx = Depends(get_ctx)):
	ctx.require('ADMIN')
	path = backups.saved_path(ctx.config, name)
	if path.is_dir():
		shutil.rmtree(path)
	else:
		path.unlink()
	return Response(status_code=204)
