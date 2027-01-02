"""A recipe's picture from a PDF (a meal kit's recipe card, say): the largest photo embedded in the page Gemini
said shows the finished dish, or in the whole PDF. The apps can't draw a PDF page to cut the photo from, as they do
from a picture, but a PDF made by a publisher keeps its photos as images of their own, the dish's the biggest (a
meal kit's card: the dish on the front, smaller step photos on the back). A scanned PDF, one image per page, gives
the whole page, so a page image is only taken when it's not the page itself.
"""

from __future__ import annotations

import io
import logging
import uuid

from ..errors import GrocyError
from .files import FilesService

log = logging.getLogger('basil_server')

MAX_PDF = 20 * 1024 * 1024
MIN_SIDE = 200  # px: smaller is an icon or a logo
MAX_SIDE = 1024  # px: recipe pictures are kept this size at most, as the apps save them


def dish_photo(pdf: bytes, page: int | None = None):
	"""The largest image embedded in that page (0-based), or in any page with None, as a PIL image; None when there's
	none big enough."""
	from pypdf import PdfReader
	from pypdf.errors import PdfReadError

	try:
		reader = PdfReader(io.BytesIO(pdf))
		if reader.is_encrypted:
			reader.decrypt('')
		if page is not None and not 0 <= page < len(reader.pages):
			return None
		pages = [reader.pages[page]] if page is not None else list(reader.pages)
	except (PdfReadError, ValueError, KeyError, TypeError) as e:
		raise GrocyError(f"That PDF couldn't be read: {e}")
	best = None
	for p in pages:
		pick = _largest(p)
		if pick is not None and (best is None or pick.size[0] * pick.size[1] > best.size[0] * best.size[1]):
			best = pick
	return best


def _largest(page):
	"""A page's largest image big enough to be a photo, unless it's the page itself (a scan)."""
	try:
		images = list(page.images)
	except (ValueError, KeyError, TypeError):
		return None
	best = None
	for im in images:
		try:
			pic = im.image
		except Exception as e:  # an image pypdf or Pillow can't decode: skip it
			log.info('PDF image %s skipped: %s', getattr(im, 'name', '?'), e)
			continue
		if pic is None or min(pic.size) < MIN_SIDE:
			continue
		if best is None or pic.size[0] * pic.size[1] > best.size[0] * best.size[1]:
			best = pic
	if best is not None and len(images) == 1:
		# One image filling the page: a scan, not a photo of the dish
		box = page.mediabox
		if abs(best.size[0] / best.size[1] - float(box.width) / float(box.height)) < 0.03:
			return None
	return best


def save_recipe_picture(db, storage_path, recipe_id: int, pdf: bytes, page: int | None = None) -> dict:
	"""Sets the recipe's picture to the dish photo on that page. -> {"picture_file_name"}; 404 when there's none."""
	recipe = db.get('recipes', recipe_id)
	if recipe is None:
		raise GrocyError('Recipe does not exist', 404)
	if not pdf.startswith(b'%PDF'):
		raise GrocyError('Send the PDF itself (application/pdf)')
	if len(pdf) > MAX_PDF:
		raise GrocyError('That PDF is too large')
	pic = dish_photo(pdf, page)
	if pic is None:
		raise GrocyError('No photo was found in the PDF', 404)
	pic = pic.convert('RGB')
	pic.thumbnail((MAX_SIDE, MAX_SIDE))
	out = io.BytesIO()
	pic.save(out, 'JPEG', quality=85)
	name = f'{uuid.uuid4().hex}.jpg'
	FilesService(storage_path).save('recipepictures', name, [out.getvalue()])
	db.update('recipes', recipe_id, {'picture_file_name': name})
	return {'picture_file_name': name}
