-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Item labels for custom entities, library style: each item can carry a code of its own, printed on its
-- label and scanned to find it again (services/item_codes.py).
--   userentities.code_prefix  the entity's code prefix ("BK" gives BK-0001, BK-0002...); NULL: no
--                             automatic codes for its items (a pre-printed sticker can still be given)
--   userentities.code_next    the next number to hand out
--   userfields.on_label       1: the field's value prints on the item's label. The first such field is
--                             the label's name, the rest smaller lines under it, in field order
--   basil_item_codes          one code per item, unique across every entity, so one scan finds it
-- grocy has nothing like these: entities and fields imported from grocy start with no prefix and nothing
-- on the label, and items with no code. The one exception is grocy's batteries, which Import from Grocy
-- turns into items: each keeps its old label's code, grcy:b:<battery id>, so old stickers still scan.

ALTER TABLE userentities ADD COLUMN code_prefix TEXT;
ALTER TABLE userentities ADD COLUMN code_next INTEGER NOT NULL DEFAULT 1 CHECK(code_next >= 1);
ALTER TABLE userfields ADD COLUMN on_label TINYINT NOT NULL DEFAULT 0 CHECK(on_label IN (0, 1));

CREATE TABLE basil_item_codes (
	code TEXT NOT NULL PRIMARY KEY COLLATE NOCASE,
	userobject_id INTEGER NOT NULL UNIQUE
);

CREATE TRIGGER basil_item_codes_object_delete AFTER DELETE ON userobjects
BEGIN
	DELETE FROM basil_item_codes WHERE userobject_id = OLD.id;
END;

CREATE TRIGGER basil_item_codes_entity_delete AFTER DELETE ON userentities
BEGIN
	DELETE FROM basil_item_codes WHERE userobject_id IN (SELECT id FROM userobjects WHERE userentity_id = OLD.id);
END;
