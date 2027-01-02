-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Which shopping list item a purchase settled (StockService._settle_list_item), so undoing that purchase puts the
-- item back as it was: its amount raised again, and unticked if the purchase ticked it (sabourinj/Basil#40).
-- A row goes once its purchase is undone, or with its list item.
--   transaction_id        stock_log.transaction_id of the purchase
--   shopping_list_row_id  shopping_list.id it settled
--   amount                how much it took off the item's amount, in the item's unit (0 when it only ticked it)
--   ticked                1 when the purchase covered the item and set its done to 1
-- Grocy never settles list items on a purchase, so an import from grocy leaves it empty.
CREATE TABLE basil_purchase_list_items (
	transaction_id TEXT NOT NULL PRIMARY KEY,
	shopping_list_row_id INTEGER NOT NULL,
	amount REAL NOT NULL DEFAULT 0,
	ticked INTEGER NOT NULL DEFAULT 0
);

CREATE TRIGGER basil_purchase_list_items_removal AFTER DELETE ON shopping_list
BEGIN
	DELETE FROM basil_purchase_list_items WHERE shopping_list_row_id = OLD.id;
END;
