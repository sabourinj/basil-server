-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- How many days Plan shows at a time, and its arrows move by, follows the user to every Basil app, like
-- the other views in 9013 (until now each device kept its own):
--   basil_user_preferences.plan_days  1, 3, 5 or 7; NULL for the apps' default
ALTER TABLE basil_user_preferences ADD COLUMN plan_days INTEGER CHECK(plan_days IN (1, 3, 5, 7));
