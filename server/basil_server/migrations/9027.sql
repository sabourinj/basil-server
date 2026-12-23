-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A meal period (meal plan section) that isn't suggested: Plan offers no chip to add to it when it's
-- open, and doesn't pick it for its leftovers and What can I make? cards. For snacks, desserts or
-- the kids' meals, planned now and then rather than every day. On until turned off.
ALTER TABLE meal_plan_sections ADD COLUMN suggest TINYINT NOT NULL DEFAULT 1 CHECK(suggest IN (0, 1));

-- A custom list whose items don't print labels: the apps offer no Print label on them, and the
-- server refuses to print one. On until turned off.
ALTER TABLE userentities ADD COLUMN print_labels TINYINT NOT NULL DEFAULT 1 CHECK(print_labels IN (0, 1));
