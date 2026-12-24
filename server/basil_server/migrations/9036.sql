-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A leftover's history outlives it. The apps delete a leftover once it's all eaten, and grocy's
-- cascade_product_removal (0207) took its stock log with it: Activity lost "Added/Used Costco Pizza+" and the
-- dashboard stopped counting it as finished or thrown out. Its stock log now stays (any other product's goes
-- as before), and basil_removed_products keeps what Activity and the dashboard need to name it.
--   id                 the product's id (ids aren't reused)
--   name, qu_id_stock, product_group_id, picture_file_name, leftover   as the product had them
--   removed            when it was deleted
CREATE TABLE basil_removed_products (
	id INTEGER NOT NULL PRIMARY KEY,
	name TEXT,
	qu_id_stock INTEGER,
	product_group_id INTEGER,
	picture_file_name TEXT,
	leftover TINYINT NOT NULL DEFAULT 0,
	removed DATETIME NOT NULL DEFAULT (datetime('now', 'localtime'))
);

CREATE TRIGGER basil_remember_removed_product AFTER DELETE ON products
BEGIN
	INSERT OR REPLACE INTO basil_removed_products (id, name, qu_id_stock, product_group_id, picture_file_name, leftover)
	VALUES (OLD.id, OLD.name, OLD.qu_id_stock, OLD.product_group_id, OLD.picture_file_name, OLD.leftover);
END;

-- grocy's cascade_product_removal (0207), unchanged but for a leftover's stock log, which stays
DROP TRIGGER cascade_product_removal;
CREATE TRIGGER cascade_product_removal AFTER DELETE ON products
BEGIN
	DELETE FROM stock
	WHERE product_id = OLD.id;

	DELETE FROM stock_log
	WHERE product_id = OLD.id
		AND OLD.leftover = 0;

	DELETE FROM product_barcodes
	WHERE product_id = OLD.id;

	DELETE FROM quantity_unit_conversions
	WHERE product_id = OLD.id;

	DELETE FROM recipes_pos
	WHERE product_id = OLD.id;

	UPDATE recipes
	SET product_id = NULL
	WHERE product_id = OLD.id;

	DELETE FROM meal_plan
	WHERE product_id = OLD.id
		AND type = 'product';

	DELETE FROM shopping_list
	WHERE product_id = OLD.id;

	DELETE FROM userfield_values
	WHERE object_id = OLD.id
		AND field_id IN (SELECT id FROM userfields WHERE entity = 'products');
END;
