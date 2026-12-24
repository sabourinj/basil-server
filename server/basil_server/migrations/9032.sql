-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Recipe requests: someone who can see the recipes asks for one to be made (services/recipe_requests.py).
--   recipe_id  recipes.id
--   user_id    users.id, who asked; once each, so a recipe's count is how many people want it
-- A recipe's requests stay until one of its meal plan entries is marked done, so cooking it settles them
-- however it's marked (the apps, grocy's own page, a school menu sync). A recipe or person deleted takes
-- theirs along.

CREATE TABLE basil_recipe_requests (
	recipe_id INTEGER NOT NULL,
	user_id INTEGER NOT NULL,
	row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime')),
	PRIMARY KEY (recipe_id, user_id)
);

CREATE TRIGGER basil_recipe_requests_cooked AFTER UPDATE OF done ON meal_plan
WHEN NEW.done = 1 AND OLD.done = 0 AND NEW.recipe_id IS NOT NULL
BEGIN
	DELETE FROM basil_recipe_requests
	WHERE recipe_id = NEW.recipe_id;
END;

CREATE TRIGGER basil_recipe_requests_cooked_new AFTER INSERT ON meal_plan
WHEN NEW.done = 1 AND NEW.recipe_id IS NOT NULL
BEGIN
	DELETE FROM basil_recipe_requests
	WHERE recipe_id = NEW.recipe_id;
END;

CREATE TRIGGER basil_recipe_requests_recipe_removal AFTER DELETE ON recipes
BEGIN
	DELETE FROM basil_recipe_requests
	WHERE recipe_id = OLD.id;
END;

CREATE TRIGGER basil_recipe_requests_user_removal AFTER DELETE ON users
BEGIN
	DELETE FROM basil_recipe_requests
	WHERE user_id = OLD.id;
END;
