-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A recipe's text-only ingredients (services/recipe_text_ingredients.py): ones written in the recipe but linked
-- to no product, such as those a recipe imported with Gemini named that the household has no product for. Grocy's
-- ingredient rows (recipes_pos) must each have a product, and an import no longer makes one, so these are kept
-- apart: the apps list them with the recipe's ingredients, as not linked to stock, and never check stock for them.
--   recipe_id    recipes.id
--   position     their order, from 1
--   name         the food, as written ("tortillas")
--   amount_text  how much, as written ("6", "2 cloves"); null when the recipe gives none
--   note         the rest of the line ("warmed"); null when none
-- Copying a recipe copies them; deleting it deletes them. Grocy has no such thing, so an import from grocy leaves
-- this empty: every imported ingredient is a product's.
CREATE TABLE basil_recipe_text_ingredients (
	id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
	recipe_id INTEGER NOT NULL,
	position INTEGER NOT NULL,
	name TEXT NOT NULL,
	amount_text TEXT,
	note TEXT,
	row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX ix_basil_recipe_text_ingredients ON basil_recipe_text_ingredients (recipe_id, position);

CREATE TRIGGER basil_recipe_text_ingredients_removal AFTER DELETE ON recipes
BEGIN
	DELETE FROM basil_recipe_text_ingredients WHERE recipe_id = OLD.id;
END;
