-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Recipes shared as public links (services/recipe_shares.py, sabourinj/Basil#36): anyone with the link sees the
-- recipe card at /share/<token>, without signing in.
--   recipe_id   recipes.id; one link per recipe
--   token       the link's secret: a random UUID (122 random bits), so it can't be guessed
--   created_by  users.id of who shared it
-- A table of its own rather than a column on recipes, so the token never goes out with /api/objects/recipes
-- (every client and grocy-shaped export reads those rows) and copying a recipe doesn't copy its link.
-- Deleting the row revokes the link; deleting the recipe deletes it. Grocy has no sharing, so an import from
-- grocy leaves this empty: imported recipes start unshared.
CREATE TABLE basil_recipe_shares (
	recipe_id INTEGER NOT NULL PRIMARY KEY,
	token TEXT NOT NULL UNIQUE,
	created_by INTEGER,
	row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime'))
);

CREATE TRIGGER basil_recipe_shares_removal AFTER DELETE ON recipes
BEGIN
	DELETE FROM basil_recipe_shares WHERE recipe_id = OLD.id;
END;
