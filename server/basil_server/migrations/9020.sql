-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- The school menu (services/school_menus.py) adds each school day's lunch to the meal plan. This table
-- remembers which meal plan entries it made, so it can change them when the menu changes, leave alone the
-- ones a person changed, and never add back one a person deleted:
--   day           the school day, YYYY-MM-DD
--   section_id    the meal it went in (meal_plan_sections.id)
--   meal_plan_id  the entry it made; NULL once that entry is gone
--   note          what it wrote, to tell its own words from a person's edit

CREATE TABLE basil_school_menus (
	day TEXT NOT NULL,
	section_id INTEGER NOT NULL,
	meal_plan_id INTEGER,
	note TEXT NOT NULL,
	PRIMARY KEY (day, section_id)
);
