"""/files/{group}/{fileName}. Port of grocy's FilesApiController.

fileName is the base64-encoded file name. For GET, "<base64 stored name>_<base64 download name>"
also works. Base64 can contain "/", so the parameter accepts slashes.
"""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import FileResponse

from ..context import Ctx
from ..deps import get_ctx
from ..errors import GrocyError, NotFound
from ..services.common import empty, is_numeric
from ..services.files import FilesService, check_group, content_type, decode_name

router = APIRouter()


def _files(ctx: Ctx) -> FilesService:
	return FilesService(ctx.config.storage_path)


@router.put('/files/{group}/{file_name:path}', status_code=204)
async def upload_file(group: str, file_name: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	check_group(group)
	name = decode_name(file_name)
	chunks = []
	async for chunk in request.stream():
		chunks.append(chunk)
	_files(ctx).save(group, name, chunks)
	return Response(status_code=204)


@router.get('/files/{group}/{file_name:path}')
def serve_file(group: str, file_name: str, request: Request, ctx: Ctx = Depends(get_ctx)):
	try:
		check_group(group)
		if '_' in file_name:
			stored, output = file_name.split('_', 1)
			name, output_name = decode_name(stored), decode_name(output)
		else:
			name = output_name = decode_name(file_name)
	except GrocyError as ex:
		raise NotFound(ex.message)

	files = _files(ctx)
	q = request.query_params
	if q.get('force_serve_as') == 'picture':
		h = q.get('best_fit_height')
		w = q.get('best_fit_width')
		path = files.downscaled(group, name,
			h if not empty(h) and is_numeric(h) else None,
			w if not empty(w) and is_numeric(w) else None)
	else:
		path = files.path(group, name)

	if not path.exists():
		raise NotFound('File not found')
	return FileResponse(path, media_type=content_type(path), headers={
		'Cache-Control': 'max-age=2592000',
		'Content-Disposition': _disposition(output_name),
	})


def _disposition(name: str) -> str:
	ascii_name = name.encode('ascii', 'replace').decode('ascii').replace('"', "'")
	if ascii_name == name:
		return f'inline; filename="{name}"'
	return f"inline; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"


@router.delete('/files/{group}/{file_name:path}', status_code=204)
def delete_file(group: str, file_name: str, ctx: Ctx = Depends(get_ctx)):
	check_group(group)
	_files(ctx).delete(group, decode_name(file_name))
	return Response(status_code=204)
