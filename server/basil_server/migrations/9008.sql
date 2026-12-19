-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A scan-only user: Basil's apps show them Scan and nothing else, and they can't switch it off on the
-- device. Off until an admin turns it on (the Users card's Access). grocy has no such column: users
-- imported from grocy get the default, or keep what they had here when their username matches.

ALTER TABLE users ADD COLUMN scan_only TINYINT NOT NULL DEFAULT 0 CHECK(scan_only IN (0, 1));
