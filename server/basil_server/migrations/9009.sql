-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- More fields grocy never had, which the Basil apps kept in custom fields until now (as 9003 did for brand,
-- leftover and do_not_buy):
--   products.parent_product               a parent product Basil made to group others
--   products.bulk                         shown on Basil Bulk's touch panel
--   product_groups.expiration_strategy    how a scan-in gets its due date: not_required, ai_estimate
--                                         (the default) or user_entry
--   product_barcodes.auto_print_label     a label prints whenever this barcode is scanned in
-- The values already in those custom fields are copied into the columns here. The fields and their values
-- stay, untouched. Import from Grocy fills the columns the same way (grocy_import.py, NATIVE_FIELDS).
-- A field counts when it's on the right entity and named or captioned as below (any case), the name
-- winning. For bulk, the field a paired Bulk panel was set to use comes first: those settings named it,
-- and they lose bulk_field here, since a panel reads products.bulk now.
-- grocy's product nesting check is set aside meanwhile, as in 9003, and put back unchanged.

ALTER TABLE products ADD COLUMN parent_product TINYINT NOT NULL DEFAULT 0 CHECK(parent_product IN (0, 1));
ALTER TABLE products ADD COLUMN bulk TINYINT NOT NULL DEFAULT 0 CHECK(bulk IN (0, 1));
ALTER TABLE product_groups ADD COLUMN expiration_strategy TEXT NOT NULL DEFAULT 'ai_estimate'
	CHECK(expiration_strategy IN ('not_required', 'ai_estimate', 'user_entry'));
ALTER TABLE product_barcodes ADD COLUMN auto_print_label TINYINT NOT NULL DEFAULT 0 CHECK(auto_print_label IN (0, 1));

DROP TRIGGER enfore_product_nesting_level;

UPDATE products
SET parent_product = 1
WHERE CAST(id AS TEXT) IN (
	SELECT object_id
	FROM userfield_values
	WHERE LOWER(TRIM(value)) IN ('1', 'true', 'yes', 'on')
		AND field_id = (
			SELECT id FROM userfields
			WHERE entity = 'products' AND type = 'checkbox'
				AND (LOWER(TRIM(name)) = 'parent_product' OR LOWER(TRIM(caption)) = 'parent product')
			ORDER BY LOWER(TRIM(name)) = 'parent_product' DESC, id
			LIMIT 1
		)
);

UPDATE products
SET bulk = 1
WHERE CAST(id AS TEXT) IN (
	SELECT object_id
	FROM userfield_values
	WHERE LOWER(TRIM(value)) IN ('1', 'true', 'yes', 'on')
		AND field_id = (
			SELECT id FROM userfields
			WHERE entity = 'products' AND type = 'checkbox'
				AND (LOWER(TRIM(name)) IN (
						SELECT LOWER(TRIM(json_extract(settings, '$.bulk_field')))
						FROM basil_devices
						WHERE kind = 'bulk' AND json_valid(settings)
					)
					OR LOWER(TRIM(name)) = 'bulk' OR LOWER(TRIM(caption)) = 'bulk')
			ORDER BY LOWER(TRIM(name)) IN (
					SELECT LOWER(TRIM(json_extract(settings, '$.bulk_field')))
					FROM basil_devices
					WHERE kind = 'bulk' AND json_valid(settings)
				) DESC,
				LOWER(TRIM(name)) = 'bulk' DESC, id
			LIMIT 1
		)
);

CREATE TRIGGER enfore_product_nesting_level BEFORE UPDATE ON products
BEGIN
	-- Currently only 1 level is supported
    SELECT CASE WHEN((
        SELECT 1
        FROM products p
        WHERE IFNULL(NEW.parent_product_id, '') != ''
            AND IFNULL(parent_product_id, '') = NEW.id
    ) NOTNULL) THEN RAISE(ABORT, 'Unsupported product nesting level detected (currently only 1 level is supported)') END;
END;

-- A preset list keeps the chosen preset: the key Basil uses (ai_estimate), or its label (AI Estimate)
UPDATE product_groups
SET expiration_strategy = (
	SELECT REPLACE(LOWER(TRIM(v.value)), ' ', '_')
	FROM userfield_values v
	WHERE v.object_id = CAST(product_groups.id AS TEXT)
		AND v.field_id = (
			SELECT id FROM userfields
			WHERE entity = 'product_groups'
				AND (LOWER(TRIM(name)) = 'expiration_strategy' OR LOWER(TRIM(caption)) = 'expiration strategy')
			ORDER BY LOWER(TRIM(name)) = 'expiration_strategy' DESC, id
			LIMIT 1
		)
)
WHERE CAST(id AS TEXT) IN (
	SELECT v.object_id
	FROM userfield_values v
	WHERE REPLACE(LOWER(TRIM(v.value)), ' ', '_') IN ('not_required', 'ai_estimate', 'user_entry')
		AND v.field_id = (
			SELECT id FROM userfields
			WHERE entity = 'product_groups'
				AND (LOWER(TRIM(name)) = 'expiration_strategy' OR LOWER(TRIM(caption)) = 'expiration strategy')
			ORDER BY LOWER(TRIM(name)) = 'expiration_strategy' DESC, id
			LIMIT 1
		)
);

UPDATE product_barcodes
SET auto_print_label = 1
WHERE CAST(id AS TEXT) IN (
	SELECT object_id
	FROM userfield_values
	WHERE LOWER(TRIM(value)) IN ('1', 'true', 'yes', 'on')
		AND field_id = (
			SELECT id FROM userfields
			WHERE entity = 'product_barcodes' AND type = 'checkbox'
				AND (LOWER(TRIM(name)) = 'auto_print_label' OR LOWER(TRIM(caption)) = 'auto print label')
			ORDER BY LOWER(TRIM(name)) = 'auto_print_label' DESC, id
			LIMIT 1
		)
);

-- A Bulk panel reads products.bulk now: its bulk_field setting goes, and the new config_version tells it so
UPDATE basil_devices
SET settings = json_remove(settings, '$.bulk_field'), config_version = config_version + 1
WHERE kind = 'bulk' AND json_valid(settings) AND json_extract(settings, '$.bulk_field') IS NOT NULL;
