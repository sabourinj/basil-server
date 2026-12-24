-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Recently added: a row for each product from the moment it's made, saying when, who made it and how they
-- were connected (a Basil Capture, a Basil Bulk panel, a phone's key, Basil Web), until someone with Manage on
-- stock has looked it over in the apps (services/product_review.py).
--   created      when the product was made (a copy keeps its original's row_created_timestamp; this doesn't)
--   created_by   users.id, or NULL when the server can't tell (products made before this migration)
--   created_via  how they were connected, as the apps show it, e.g. "Basil Capture · Kitchen"
--   reviewed     when it was looked over (NULL: still waiting), and reviewed_by who did (users.id)
-- Products already here: the last 30 days' wait for review, older ones count as looked over.
CREATE TABLE basil_product_review (
	product_id INTEGER NOT NULL PRIMARY KEY,
	created DATETIME NOT NULL DEFAULT (datetime('now', 'localtime')),
	created_by INTEGER,
	created_via TEXT,
	reviewed DATETIME,
	reviewed_by INTEGER
);

CREATE INDEX ix_basil_product_review_waiting ON basil_product_review (reviewed, created);

-- However a product is made (the API, a server lookup, a recipe from an idea, Import from Grocy), it waits
CREATE TRIGGER basil_product_review_new AFTER INSERT ON products
BEGIN
	INSERT OR IGNORE INTO basil_product_review (product_id) VALUES (NEW.id);
END;

CREATE TRIGGER basil_product_review_removal AFTER DELETE ON products
BEGIN
	DELETE FROM basil_product_review WHERE product_id = OLD.id;
END;

INSERT INTO basil_product_review (product_id, created, reviewed)
SELECT id, COALESCE(row_created_timestamp, datetime('now', 'localtime')),
	CASE WHEN row_created_timestamp >= datetime('now', 'localtime', '-30 days') THEN NULL ELSE datetime('now', 'localtime') END
FROM products;
