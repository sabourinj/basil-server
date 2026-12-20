-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- How each user likes their lists shown, following them to every Basil app (until now each device kept
-- its own):
--   basil_user_preferences.stock_sort   'smart' (needs attention first), 'due', 'purchased' or 'name';
--                                        NULL for the apps' default
--   basil_user_preferences.chores_view  'when' or 'person'; NULL for the default
--   basil_user_preferences.chores_mine  1: Chores' "My turn" filter is on: only the user's own chores, in
--                                        either view; 0, the default: everyone's
--   basil_entity_views                  one row per user and custom entity: 'list', 'grid' or 'tiles'
-- grocy has nothing like these: users imported from grocy start with the defaults. A user whose username
-- already exists here keeps theirs, and their custom entities' views carry over by entity name.

ALTER TABLE basil_user_preferences ADD COLUMN stock_sort TEXT CHECK(stock_sort IN ('smart', 'due', 'purchased', 'name'));
ALTER TABLE basil_user_preferences ADD COLUMN chores_view TEXT CHECK(chores_view IN ('when', 'person'));
ALTER TABLE basil_user_preferences ADD COLUMN chores_mine TINYINT NOT NULL DEFAULT 0 CHECK(chores_mine IN (0, 1));

CREATE TABLE basil_entity_views (
	user_id INTEGER NOT NULL,
	userentity_id INTEGER NOT NULL,
	view TEXT NOT NULL CHECK(view IN ('list', 'grid', 'tiles')),
	PRIMARY KEY (user_id, userentity_id)
);

CREATE TRIGGER basil_entity_views_user_delete AFTER DELETE ON users
BEGIN
	DELETE FROM basil_entity_views WHERE user_id = OLD.id;
END;

CREATE TRIGGER basil_entity_views_entity_delete AFTER DELETE ON userentities
BEGIN
	DELETE FROM basil_entity_views WHERE userentity_id = OLD.id;
END;
