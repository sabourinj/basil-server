-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Each user's own preferences, which follow them to every Basil app: one row per user, typed columns
-- (not grocy's key-value user_settings). nav_order is the menu's order, a JSON array of item ids such
-- as ["scan", "stock", "shop", "recipes", "plan", "chores", "entity/3"]; NULL means the default order.
-- grocy has nothing like it: users imported from grocy get no row, and one whose username already
-- exists here keeps theirs.

CREATE TABLE basil_user_preferences (
	user_id INTEGER NOT NULL PRIMARY KEY,
	nav_order TEXT,
	row_updated_timestamp DATETIME DEFAULT (datetime('now', 'localtime'))
);

CREATE TRIGGER basil_user_preferences_user_delete AFTER DELETE ON users
BEGIN
	DELETE FROM basil_user_preferences WHERE user_id = OLD.id;
END;
