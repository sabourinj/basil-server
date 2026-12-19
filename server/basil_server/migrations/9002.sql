-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Whether a user may use the server's Gemini key for Basil's AI features (/api/basil/gemini).
-- Everyone may, until an admin turns it off on the admin page. grocy has no such column: users
-- imported from grocy get the default, or keep what they had here when their username matches.

ALTER TABLE users ADD COLUMN ai_allowed TINYINT NOT NULL DEFAULT 1 CHECK(ai_allowed IN (0, 1));
