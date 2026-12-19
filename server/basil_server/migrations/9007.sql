-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Basil Bulk's touch panels pair too (kind 'bulk'). A Bulk has no MQTT topics, so topic_prefix may be NULL
-- (UNIQUE still holds for Captures: SQLite allows any number of NULLs). SQLite can't change a CHECK in
-- place, so the table is rebuilt and its rows copied unchanged.
-- grocy has no devices: an import from grocy carries basil-server's own devices across as they are.

CREATE TABLE basil_devices_9007 (
	id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
	name TEXT NOT NULL,
	kind TEXT NOT NULL CHECK(kind IN ('capture', 'bulk')),
	api_key_id INTEGER,
	user_id INTEGER NOT NULL,
	topic_prefix TEXT UNIQUE,
	settings TEXT NOT NULL DEFAULT '{}',
	config_version INTEGER NOT NULL DEFAULT 1,
	hardware_id TEXT,
	hostname TEXT,
	version TEXT,
	status TEXT,
	last_seen DATETIME,
	row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime'))
);

INSERT INTO basil_devices_9007 (id, name, kind, api_key_id, user_id, topic_prefix, settings, config_version,
	hardware_id, hostname, version, status, last_seen, row_created_timestamp)
SELECT id, name, kind, api_key_id, user_id, topic_prefix, settings, config_version,
	hardware_id, hostname, version, status, last_seen, row_created_timestamp
FROM basil_devices;

DROP TABLE basil_devices;
ALTER TABLE basil_devices_9007 RENAME TO basil_devices;
