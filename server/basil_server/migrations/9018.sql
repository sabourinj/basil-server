-- basil-server's own migration (numbered above grocy's, which end before 8888).
-- Whether a custom entity's cards show its items' codes (item labels, migration 9015):
--   userentities.codes_on_cards  1, the default: the list's cards (list, grid and tiles) show each item's
--                                code by its name; 0: only the item's own page and its label show it.
--                                Scanning and searching find the code either way
-- grocy has nothing like it, and its items have no codes: entities imported from grocy, and every one
-- already here, get 1, so cards look as they did.

ALTER TABLE userentities ADD COLUMN codes_on_cards TINYINT NOT NULL DEFAULT 1 CHECK(codes_on_cards IN (0, 1));
