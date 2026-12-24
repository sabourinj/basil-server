-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- A fifth module level, Mine, between View and Edit (services/module_access.py): on Chores, check off the chores
-- assigned to you; on a custom entity, change the items a people field tags you on. Only those modules take it.
-- SQLite can't loosen 9006's CHECK in place, so the table is rebuilt with every row as it was.
-- Import from Grocy fills nothing new: grocy has no such level, so imported users keep the levels their grocy
-- permissions give (none of them Mine).
-- Its delete triggers live on users and userentities, so they go first and come back after
DROP TRIGGER basil_module_access_user_delete;
DROP TRIGGER basil_module_access_entity_delete;
CREATE TABLE basil_module_access_9038 (
	user_id INTEGER NOT NULL,
	module TEXT NOT NULL,
	access TEXT NOT NULL CHECK(access IN ('none', 'view', 'mine', 'edit', 'manage')),
	PRIMARY KEY (user_id, module)
);
INSERT INTO basil_module_access_9038 (user_id, module, access) SELECT user_id, module, access FROM basil_module_access;
DROP TABLE basil_module_access;
ALTER TABLE basil_module_access_9038 RENAME TO basil_module_access;

CREATE TRIGGER basil_module_access_user_delete AFTER DELETE ON users
	BEGIN DELETE FROM basil_module_access WHERE user_id = OLD.id; END;
CREATE TRIGGER basil_module_access_entity_delete AFTER DELETE ON userentities
	BEGIN DELETE FROM basil_module_access WHERE module = 'entity:' || OLD.id; END;
