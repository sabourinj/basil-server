-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- start_screen: the menu item each Basil app opens to for this user, an id from the same set as
-- nav_order ("stock", "chores", "entity/3", ...); NULL means the app's own default. grocy has
-- nothing like it: users imported from grocy get no row, and one whose username already exists
-- here keeps theirs.

ALTER TABLE basil_user_preferences ADD COLUMN start_screen TEXT;
