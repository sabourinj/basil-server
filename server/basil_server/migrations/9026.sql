-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A service account: a device or integration (a scanner, Home Assistant), not a person. It signs in
-- and works as before, but isn't listed as one of the household's people: /api/users leaves it out
-- (?include_service=1 keeps it, for the admin page), as do a Log field's people and a school's users.
-- Off until an admin turns it on (the Users card's Access).

ALTER TABLE users ADD COLUMN service TINYINT NOT NULL DEFAULT 0 CHECK(service IN (0, 1));
