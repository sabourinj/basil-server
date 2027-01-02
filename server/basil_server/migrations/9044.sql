-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Products shared with Open Food Facts from Activity review, or declined there (services/off_contribute.py,
-- sabourinj/Basil#31). One row per try: what was sent, when, by whom, and how it went.
--   product_id  products.id; set to null when the product is deleted, so the record of what OFF got stays
--   barcode     OFF knows products by barcode, and a product can have several
--   status      sent: everything went; partial: the fields went but a photo didn't; failed: nothing went;
--               declined: someone chose "Not this one", so Activity review stops offering it
--   fields      JSON {"product_name": ..., "brands": ..., "quantity": ...}: exactly the fields sent (only ones
--               OFF didn't have: Basil never overwrites what OFF already has)
--   images      JSON {"front": {"imgid": ...}, ...}: the photos OFF took; the photos themselves aren't kept
--   server      world.openfoodfacts.org, or the staging server world.openfoodfacts.net
--   error       what went wrong, for partial and failed
--   created_by  users.id of who sent or declined it
-- There's no unique key: a barcode can get several contributions (the product first, a missing photo later).
-- The server refuses only a send whose every field and photo an earlier row already sent to the same server.
-- Grocy has no such data, so an import from grocy leaves this empty: imported products with barcodes are simply
-- offered again, once someone reviews them with the package in hand.
CREATE TABLE basil_off_contributions (
	id INTEGER PRIMARY KEY AUTOINCREMENT,
	product_id INTEGER,
	barcode TEXT NOT NULL,
	status TEXT NOT NULL CHECK(status IN ('sent', 'partial', 'failed', 'declined')),
	fields TEXT,
	images TEXT,
	server TEXT NOT NULL DEFAULT 'world.openfoodfacts.org',
	error TEXT,
	created_by INTEGER,
	created DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX ix_basil_off_contributions_barcode ON basil_off_contributions(barcode, server);
CREATE INDEX ix_basil_off_contributions_product ON basil_off_contributions(product_id);

CREATE TRIGGER basil_off_contributions_product_removal AFTER DELETE ON products
BEGIN
	UPDATE basil_off_contributions SET product_id = NULL WHERE product_id = OLD.id;
END;
