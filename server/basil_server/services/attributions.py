"""The outside sources whose data this server brings into the household, for the apps' Settings › About ›
Attributions (sabourinj/Basil#31). Only the ones in use are listed:

	a barcode catalog     while an admin has it on (Product lookup on the admin page)
	a field lookup        while a custom list's field looks its code up there (userfields.lookup, migration 9012)
	Gemini                while the server has a Gemini key
	a school menu service while a school's menu comes from it

What each asks for, read from its own terms in January 2027: Open Food Facts and Open Products Facts want
their name, a link and the licence (the database ODbL, photos CC BY-SA 3.0); MusicBrainz's core data is CC0;
cover art is its owners'; the rest ask for no credit, and are named because their data is shown.
"""

from __future__ import annotations

import json

from . import catalogs, field_lookup, school_menus

OPEN_FACTS = 'ODbL · photos CC BY-SA'

# id -> {"what", "who", "license", "url"}
CREDITS = {
	'openfoodfacts': {'what': 'Product data and pictures', 'who': 'Open Food Facts contributors', 'license': OPEN_FACTS,
		'url': 'https://world.openfoodfacts.org'},
	'openproductsfacts': {'what': 'Non-food product data', 'who': 'Open Products Facts contributors', 'license': OPEN_FACTS,
		'url': 'https://world.openproductsfacts.org'},
	'upcitemdb': {'what': 'Product data', 'who': 'UPCitemdb', 'license': 'UPCitemdb terms', 'url': 'https://www.upcitemdb.com'},
	'openlibrary': {'what': 'Book data and covers', 'who': 'Open Library, Internet Archive', 'license': 'Open data',
		'url': 'https://openlibrary.org'},
	'googlebooks': {'what': 'Book data', 'who': 'Google Books', 'license': 'Google Books terms', 'url': 'https://books.google.com'},
	'musicbrainz': {'what': 'Music data', 'who': 'MusicBrainz, MetaBrainz Foundation', 'license': 'CC0', 'url': 'https://musicbrainz.org'},
	'coverartarchive': {'what': 'Album covers', 'who': 'Cover Art Archive', 'license': '© their owners',
		'url': 'https://coverartarchive.org'},
	'vpic': {'what': 'Vehicle data', 'who': 'NHTSA vPIC, U.S. Department of Transportation', 'license': 'Public domain',
		'url': 'https://vpic.nhtsa.dot.gov'},
	'crossref': {'what': 'Paper data', 'who': 'Crossref', 'license': 'Open metadata', 'url': 'https://www.crossref.org'},
	'tmdb': {'what': 'Movie data and posters', 'who': 'TMDB',
		'license': 'This product uses the TMDB API but is not endorsed or certified by TMDB.', 'url': 'https://www.themoviedb.org'},
	'wikidata': {'what': 'Movie data', 'who': 'Wikidata contributors', 'license': 'CC0', 'url': 'https://www.wikidata.org'},
	'gemini': {'what': 'AI suggestions', 'who': 'Google Gemini', 'license': 'Gemini API terms', 'url': 'https://ai.google.dev'},
}

# A field lookup's source -> the credits it brings. Books' and products' covers can also come from the barcode
# catalogs, which are listed while they're on anyway
LOOKUP_SOURCES = {
	'books': ('openlibrary', 'googlebooks'),
	'music': ('musicbrainz', 'coverartarchive'),
	'vehicles': ('vpic',),
	'papers': ('crossref',),
	'products': (),
	# Movies: TMDB while the admin has set a key, else Wikidata (see in_use)
	'movies': ('tmdb', 'wikidata'),
}

# A school menu service -> its site. The menus are the school district's; a calendar link (ical) is the
# household's own, so it isn't listed
MENU_SITES = {
	'mealviewer': ('MealViewer', 'https://schools.mealviewer.com'),
	'nutrislice': ('Nutrislice', 'https://www.nutrislice.com'),
	'schoolcafe': ('SchoolCafé', 'https://www.schoolcafe.com'),
	'healthepro': ('Health-e Pro', 'https://menus.healthepro.com'),
}


def lookups_in_use(db) -> set[str]:
	"""The field lookup sources some custom field uses."""
	used = set()
	for row in db.query("SELECT lookup FROM userfields WHERE lookup IS NOT NULL AND lookup != ''"):
		try:
			source = json.loads(row['lookup']).get('source')
		except (ValueError, AttributeError):
			continue
		if source in field_lookup.SOURCES:
			used.add(source)
	return used


def in_use(db, config) -> list[dict]:
	"""[{"id", "what", "who", "license", "url"}] for each source in use, the catalogs first in the admin's order."""
	ids: list[str] = [p['id'] for p in catalogs.providers(config) if p['on'] and p['id'] in CREDITS]
	used = lookups_in_use(db)
	for source in field_lookup.SOURCES:
		if source in used:
			brings = LOOKUP_SOURCES.get(source, ())
			if source == 'movies':
				brings = ('tmdb',) if config.tmdb_api_key else ('wikidata',)
			ids += [i for i in brings if i not in ids]
	if config.gemini_api_key:
		ids.append('gemini')
	out = [{'id': i, **CREDITS[i]} for i in ids]
	for service in dict.fromkeys(s['service'] for s in school_menus.schools(config)):
		if service in MENU_SITES:
			name, url = MENU_SITES[service]
			out.append({'id': f'menus-{service}', 'what': 'School menus', 'who': f'{name}, for the school district',
				'license': "The district's", 'url': url})
	return out
