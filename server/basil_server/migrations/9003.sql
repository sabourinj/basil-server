-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Product fields grocy never had, which the Basil apps kept in products custom fields until now:
--   brand       shown and edited in the apps, filled in from the barcode catalogs
--   leftover    a product made for cooked leftovers, deleted once it's all eaten
--   do_not_buy  the apps warn before it's bought or added to a list
-- The values already in those custom fields are copied into the columns here. The fields and their
-- values stay, untouched. Import from Grocy fills the columns the same way (grocy_import.py).
-- A field counts when it's on products and named or captioned as below (any case), the name winning:
-- a text field for brand, a checkbox for the flags.

ALTER TABLE products ADD COLUMN brand TEXT;
ALTER TABLE products ADD COLUMN leftover TINYINT NOT NULL DEFAULT 0 CHECK(leftover IN (0, 1));
ALTER TABLE products ADD COLUMN do_not_buy TINYINT NOT NULL DEFAULT 0 CHECK(do_not_buy IN (0, 1));

UPDATE products
SET brand = NULLIF(TRIM((
	SELECT v.value
	FROM userfield_values v
	WHERE v.object_id = CAST(products.id AS TEXT)
		AND v.field_id = (
			SELECT id FROM userfields
			WHERE entity = 'products' AND type LIKE 'text%'
				AND (LOWER(TRIM(name)) = 'brand' OR LOWER(TRIM(caption)) = 'brand')
			ORDER BY LOWER(TRIM(name)) = 'brand' DESC, id
			LIMIT 1
		)
)), '');

UPDATE products
SET leftover = 1
WHERE CAST(id AS TEXT) IN (
	SELECT object_id
	FROM userfield_values
	WHERE LOWER(TRIM(value)) IN ('1', 'true', 'yes', 'on')
		AND field_id = (
			SELECT id FROM userfields
			WHERE entity = 'products' AND type = 'checkbox'
				AND (LOWER(TRIM(name)) = 'leftover' OR LOWER(TRIM(caption)) = 'leftover')
			ORDER BY LOWER(TRIM(name)) = 'leftover' DESC, id
			LIMIT 1
		)
);

UPDATE products
SET do_not_buy = 1
WHERE CAST(id AS TEXT) IN (
	SELECT object_id
	FROM userfield_values
	WHERE LOWER(TRIM(value)) IN ('1', 'true', 'yes', 'on')
		AND field_id = (
			SELECT id FROM userfields
			WHERE entity = 'products' AND type = 'checkbox'
				AND (LOWER(TRIM(name)) = 'do_not_buy' OR LOWER(TRIM(caption)) = 'do not buy')
			ORDER BY LOWER(TRIM(name)) = 'do_not_buy' DESC, id
			LIMIT 1
		)
);
