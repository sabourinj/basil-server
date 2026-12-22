-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A school meal (services/school_menus.py, migration 9020) can be hidden for a day: its entry leaves the
-- meal plan, and the server remembers it so the apps can show it again.
--   hidden  1: a person hid (deleted) it; 0: it's in the plan, or a person changed it and it's theirs now
-- A hidden one's note follows the menu, '' on a day that became a day off, so showing it again shows
-- what the school serves.

ALTER TABLE basil_school_menus ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;
