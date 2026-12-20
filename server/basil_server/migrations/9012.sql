-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Two settings on a custom field, which grocy has nothing like:
--   userfields.scan_barcode  the apps offer a barcode scan into the field (any type; meant for single-line text
--                            and number fields)
--   userfields.lookup        JSON or NULL: {"source": "books", "fill": {"title": "<field name>", ...}}. A code in
--                            the field is looked up in that public database (GET /api/basil/lookup/{source}/{code},
--                            services/field_lookup.py) and fills the entity's other fields from what it finds.
-- Fields imported from grocy get neither: scan_barcode 0, lookup NULL.

ALTER TABLE userfields ADD COLUMN scan_barcode TINYINT NOT NULL DEFAULT 0 CHECK(scan_barcode IN (0, 1));
ALTER TABLE userfields ADD COLUMN lookup TEXT;
