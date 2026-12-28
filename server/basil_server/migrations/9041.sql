-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Which planned meal a leftover's consume marked as eaten (StockService.planned_leftover_eaten), so undoing that
-- consume un-marks the same meal and no other (sabourinj/Basil#20). A row goes once its consume is undone.
--   transaction_id  stock_log.transaction_id of the consume
--   meal_plan_id    meal_plan.id it marked done
-- Grocy never marks meals from a consume, so an import from grocy leaves it empty.
CREATE TABLE basil_leftover_meals (
	transaction_id TEXT NOT NULL PRIMARY KEY,
	meal_plan_id INTEGER NOT NULL
);

CREATE TRIGGER basil_leftover_meals_removal AFTER DELETE ON meal_plan
BEGIN
	DELETE FROM basil_leftover_meals WHERE meal_plan_id = OLD.id;
END;
