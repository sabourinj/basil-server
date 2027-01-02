"""A recipe's picture from an imported PDF (services/pdf_pictures.py): the largest photo embedded in a page."""

import base64
import io

from PIL import Image


def jpeg(w, h, color):
	out = io.BytesIO()
	Image.new('RGB', (w, h), color).save(out, 'JPEG')
	return out.getvalue()


def pdf(pages):
	"""A PDF of US-letter pages, each [(jpeg bytes, w, h, x, y, shown w, shown h)], drawn where given."""
	objs = []

	def add(body: bytes) -> int:
		objs.append(body)
		return len(objs)

	catalog = add(b'')
	tree = add(b'')
	kids = []
	for images in pages:
		names, draw = [], []
		for n, (data, w, h, x, y, sw, sh) in enumerate(images):
			ref = add(b'<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB /BitsPerComponent 8 '
				b'/Filter /DCTDecode /Length %d >>\nstream\n' % (w, h, len(data)) + data + b'\nendstream')
			names.append(b'/Im%d %d 0 R' % (n, ref))
			draw.append(b'q %d 0 0 %d %d %d cm /Im%d Do Q' % (sw, sh, x, y, n))
		content = b'\n'.join(draw)
		cref = add(b'<< /Length %d >>\nstream\n' % len(content) + content + b'\nendstream')
		kids.append(add(b'<< /Type /Page /Parent %d 0 R /MediaBox [0 0 612 792] /Resources << /XObject << %s >> >> /Contents %d 0 R >>'
			% (tree, b' '.join(names), cref)))
	objs[catalog - 1] = b'<< /Type /Catalog /Pages %d 0 R >>' % tree
	objs[tree - 1] = b'<< /Type /Pages /Kids [%s] /Count %d >>' % (b' '.join(b'%d 0 R' % k for k in kids), len(kids))
	out = io.BytesIO()
	out.write(b'%PDF-1.4\n')
	offsets = []
	for i, body in enumerate(objs, 1):
		offsets.append(out.tell())
		out.write(b'%d 0 obj\n' % i + body + b'\nendobj\n')
	xref = out.tell()
	out.write(b'xref\n0 %d\n0000000000 65535 f \n' % (len(objs) + 1))
	for off in offsets:
		out.write(b'%010d 00000 n \n' % off)
	out.write(b'trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n' % (len(objs) + 1, catalog, xref))
	return out.getvalue()


def recipe(api):
	return api.post('/objects/recipes', {'name': 'Honey Mustard Chicken', 'base_servings': 2, 'type': 'normal'})['created_object_id']


def post_pdf(client, key, rid, body, page=0):
	return client.post(f'/api/basil/recipes/{rid}/picture-from-pdf?page={page}', content=body,
		headers={'GROCY-API-KEY': key, 'Content-Type': 'application/pdf'})


CARD_PAGES = [
	# The card's front: a logo, the dish photo and an icon
	[(jpeg(150, 120, 'blue'), 150, 120, 20, 700, 60, 48), (jpeg(1200, 1200, 'orange'), 1200, 1200, 300, 300, 280, 280),
		(jpeg(140, 100, 'gray'), 140, 100, 40, 40, 30, 20)],
	# The back: step photos, smaller
	[(jpeg(538, 364, 'green'), 538, 364, 40, 500, 200, 135), (jpeg(538, 364, 'red'), 538, 364, 320, 500, 200, 135)],
]
CARD = pdf(CARD_PAGES)


def test_the_largest_photo_on_the_page_becomes_the_picture(api, client):
	rid = recipe(api)
	res = post_pdf(client, api.key, rid, CARD, page=0)
	assert res.status_code == 200, res.text
	name = res.json()['picture_file_name']
	assert api.get(f'/objects/recipes/{rid}')['picture_file_name'] == name
	got = client.get('/api/files/recipepictures/' + base64.b64encode(name.encode()).decode(), headers={"GROCY-API-KEY": api.key})
	pic = Image.open(io.BytesIO(got.content))
	assert pic.size == (1024, 1024) and pic.getpixel((512, 512))[0] > 200  # the orange photo, shrunk to 1024


def test_without_a_page_the_largest_photo_in_the_pdf(api, client):
	rid = recipe(api)
	back_first = pdf([CARD_PAGES[1], CARD_PAGES[0]])
	res = client.post(f'/api/basil/recipes/{rid}/picture-from-pdf', content=back_first, headers={'GROCY-API-KEY': api.key, 'Content-Type': 'application/pdf'})
	assert res.status_code == 200, res.text
	got = client.get('/api/files/recipepictures/' + base64.b64encode(res.json()['picture_file_name'].encode()).decode(), headers={'GROCY-API-KEY': api.key})
	assert Image.open(io.BytesIO(got.content)).size == (1024, 1024)  # the dish on the second page, not a step photo


def test_another_page(api, client):
	rid = recipe(api)
	assert post_pdf(client, api.key, rid, CARD, page=1).status_code == 200


def test_no_photo_no_picture(api, client):
	rid = recipe(api)
	icons = pdf([[(jpeg(150, 120, 'blue'), 150, 120, 20, 700, 60, 48)]])
	assert post_pdf(client, api.key, rid, icons).status_code == 404
	assert post_pdf(client, api.key, rid, CARD, page=5).status_code == 404
	# A scan: one image the shape of the page is the page, not a photo of the dish
	scan = pdf([[(jpeg(1275, 1650, 'white'), 1275, 1650, 0, 0, 612, 792)]])
	assert post_pdf(client, api.key, rid, scan).status_code == 404
	assert not api.get(f'/objects/recipes/{rid}')['picture_file_name']


def test_bad_requests(api, client):
	rid = recipe(api)
	assert post_pdf(client, api.key, rid, b'not a pdf').status_code == 400
	assert post_pdf(client, api.key, 999999, CARD).status_code == 404


def test_the_feature_is_listed(api):
	assert 'recipe_pdf_picture' in api.get('/system/info')['server']['features']
