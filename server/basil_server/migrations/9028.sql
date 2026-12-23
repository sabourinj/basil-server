-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Whether a custom entity shows on Dashboards (services/dashboard.py):
--   userentities.show_on_dashboard  1: Dashboards shows how many items were added over the period, its Log
--                                   fields' totals by person and by week, and counts by its pick-from-a-list
--                                   fields; 0, the default: it isn't on Dashboards
-- grocy has nothing like it.

ALTER TABLE userentities ADD COLUMN show_on_dashboard TINYINT NOT NULL DEFAULT 0 CHECK(show_on_dashboard IN (0, 1));
