-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A note on the shopping list (no product) can say which product group it files under and which store
-- it comes from, as a product's would: the apps group it with the dairy and let the store filter find it.
-- A product's row leaves them empty and goes by its product's, as before.
--   shopping_list.product_group_id      product_groups.id, or NULL
--   shopping_list.shopping_location_id  shopping_locations.id (a store), or NULL
ALTER TABLE shopping_list ADD COLUMN product_group_id INTEGER;
ALTER TABLE shopping_list ADD COLUMN shopping_location_id INTEGER;

-- A group or store deleted: the notes filed under it are filed under nothing
CREATE TRIGGER basil_shopping_list_group_removal AFTER DELETE ON product_groups
BEGIN
	UPDATE shopping_list SET product_group_id = NULL WHERE product_group_id = OLD.id;
END;

CREATE TRIGGER basil_shopping_list_store_removal AFTER DELETE ON shopping_locations
BEGIN
	UPDATE shopping_list SET shopping_location_id = NULL WHERE shopping_location_id = OLD.id;
END;
