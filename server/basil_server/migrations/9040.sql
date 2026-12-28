-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Stock's view, list, grid or tiles as each custom list has (basil_entity_views), follows the user to every
-- Basil app, like the other views in 9013 and 9029:
--   basil_user_preferences.stock_view  'list', 'grid' or 'tiles'; NULL for the apps' default (grid)
ALTER TABLE basil_user_preferences ADD COLUMN stock_view TEXT CHECK(stock_view IN ('list', 'grid', 'tiles'));
