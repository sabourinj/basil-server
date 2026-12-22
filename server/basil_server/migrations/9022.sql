-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Several schools can each send their menu to their own meals, and each school has the users who eat
-- there (the admin page's School menus; services/school_menus.py). A school meal comes tagged with its
-- school's users; a person can untag one for a day, e.g. a kid who brings lunch from home:
--   users  the user ids having this meal, as JSON, e.g. [3, 5]; NULL: the school's users, as they are now

ALTER TABLE basil_school_menus ADD COLUMN users TEXT;
