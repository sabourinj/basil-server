-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A recipe's instructions as ordered steps, for the apps' cooking mode (services/recipe_steps.py):
--   recipe_id  recipes.id
--   position   its order, from 1
--   text       the step, plain text
-- grocy's recipes.description still holds them too, as an HTML numbered list, so grocy and its other
-- clients keep showing the instructions. A description edited elsewhere wins: its steps are read from it.

CREATE TABLE basil_recipe_steps (
	id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
	recipe_id INTEGER NOT NULL,
	position INTEGER NOT NULL,
	text TEXT NOT NULL,
	row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX ix_basil_recipe_steps ON basil_recipe_steps (recipe_id, position);

CREATE TRIGGER basil_recipe_steps_removal AFTER DELETE ON recipes
BEGIN
	DELETE FROM basil_recipe_steps
	WHERE recipe_id = OLD.id;
END;
