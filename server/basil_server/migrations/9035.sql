-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Activity: who added a row, and how they were connected (a Basil Capture, a Basil Bulk panel, a phone's key,
-- Basil Web, Home Assistant), for the tables Activity reads that don't say so themselves (services/activity.py).
-- Written by Database.insert for every request from the moment this exists: older rows have none, and
-- Activity shows them with only what the table itself knows (stock_log's and chores_log's own user).
--   source   the table: stock_log, chores_log, shopping_list, meal_plan, recipes, userobjects and the rest
--   row_id   the row's id in it
--   user_id  users.id of whoever added it (the user acted as, when an admin acts as someone)
--   via      how they were connected, as the apps show it, e.g. "Basil Capture · Kitchen"
CREATE TABLE basil_activity_origin (
	source TEXT NOT NULL,
	row_id INTEGER NOT NULL,
	user_id INTEGER,
	via TEXT,
	PRIMARY KEY (source, row_id)
) WITHOUT ROWID;
