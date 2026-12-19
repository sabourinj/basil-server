-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Devices paired with this server, such as Basil Capture's scanner Pis (/api/basil/devices). Each one
-- has its own API key in api_keys, revoked when the device is removed, and acts as user_id.
-- grocy has no devices, so an import from grocy leaves this table empty: devices pair again.

CREATE TABLE basil_devices (
	id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT UNIQUE,
	name TEXT NOT NULL,
	kind TEXT NOT NULL CHECK(kind IN ('capture')),
	api_key_id INTEGER,
	user_id INTEGER NOT NULL,
	topic_prefix TEXT NOT NULL UNIQUE,
	settings TEXT NOT NULL DEFAULT '{}',
	config_version INTEGER NOT NULL DEFAULT 1,
	hardware_id TEXT,
	hostname TEXT,
	version TEXT,
	status TEXT,
	last_seen DATETIME,
	row_created_timestamp DATETIME DEFAULT (datetime('now', 'localtime'))
);
