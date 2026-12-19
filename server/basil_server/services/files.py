"""File storage in data/storage/<group>/<name>. Port of grocy's FilesService."""

from __future__ import annotations

import base64
import binascii
import mimetypes
import re
from pathlib import Path

from PIL import Image, UnidentifiedImageError

from ..errors import GrocyError
from ..spec import file_groups

VALID_NAME = re.compile(r'^[^/?*;:{}\\]+\.[^/?*;:{}\\]+$')


def check_group(group: str):
	if group not in file_groups():
		raise GrocyError('Invalid file group')


def decode_name(encoded: str) -> str:
	"""File names travel base64-encoded in URLs."""
	try:
		padded = encoded + '=' * (-len(encoded) % 4)
		name = base64.b64decode(padded, validate=False).decode('utf-8')
	except (binascii.Error, UnicodeDecodeError, ValueError):
		raise GrocyError('Invalid filename')
	if not VALID_NAME.match(name):
		raise GrocyError('Invalid filename')
	return name


class FilesService:
	def __init__(self, storage_path: Path):
		self.storage = Path(storage_path)

	def path(self, group: str, name: str) -> Path:
		folder = self.storage / group
		folder.mkdir(parents=True, exist_ok=True)
		p = (folder / name).resolve()
		if p.parent != folder.resolve():
			raise GrocyError('Invalid filename')
		return p

	def save(self, group: str, name: str, chunks) -> None:
		p = self.path(group, name)
		try:
			f = open(p, 'xb')
		except FileExistsError:
			raise GrocyError(f'Error while creating file {name}')
		with f:
			for chunk in chunks:
				f.write(chunk)

	def delete(self, group: str, name: str) -> None:
		p = self.path(group, name)
		if not p.exists():
			return
		if _is_image(p):
			# Also delete the downscaled copies
			for other in p.parent.glob(p.stem + '__downscaledto*'):
				other.unlink(missing_ok=True)
		p.unlink()

	def downscaled(self, group: str, name: str, best_fit_height=None, best_fit_width=None) -> Path:
		original = self.path(group, name)
		h = int(best_fit_height) if best_fit_height else None
		w = int(best_fit_width) if best_fit_width else None
		target = self.path(group, f"{original.stem}__downscaledto{h or 'auto'}x{w or 'auto'}{original.suffix}")
		if target.exists():
			return target
		if not original.exists():
			return original
		try:
			with Image.open(original) as img:
				iw, ih = img.size
				if h and w:
					scale = min(w / iw, h / ih)
				elif h:
					scale = h / ih
				elif w:
					scale = w / iw
				else:
					scale = 1
				scale = min(scale, 1)  # Never enlarge
				size = (max(1, round(iw * scale)), max(1, round(ih * scale)))
				out = img.resize(size, Image.LANCZOS) if size != img.size else img.copy()
				out.save(target, format=img.format)
		except (UnidentifiedImageError, OSError, ValueError):
			return original
		return target


def _is_image(p: Path) -> bool:
	try:
		with Image.open(p) as img:
			img.verify()
		return True
	except Exception:
		return False


def content_type(p: Path) -> str:
	return mimetypes.guess_type(p.name)[0] or 'application/octet-stream'
