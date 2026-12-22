-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A Log field on a custom entity: a number field whose value is the total of what was logged, each entry
-- with who, when and how much, so the apps can say who read how much this week.
--   userfields.log   JSON or NULL: {"unit": "minutes", "step": 20}. Set, the field is a log; its value in
--                    userfield_values is the total of its entries, kept up to date by the server, so grocy and
--                    other clients still see a number.
--   basil_field_log  the entries: the field and item, who it was (users.id, or NULL for a starting total), how
--                    much, when, an optional note, and the user who logged it.
-- 9023 is left for recipe steps.

ALTER TABLE userfields ADD COLUMN log TEXT;

CREATE TABLE basil_field_log (
	id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
	field_id INTEGER NOT NULL,
	object_id TEXT NOT NULL,
	user_id INTEGER,
	amount REAL NOT NULL,
	at DATETIME NOT NULL DEFAULT (datetime('now', 'localtime')),
	note TEXT,
	logged_by INTEGER,
	row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime'))
);

CREATE INDEX ix_basil_field_log ON basil_field_log (field_id, object_id);
