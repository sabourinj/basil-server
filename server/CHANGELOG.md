# Changelog

## Unreleased

- **Produce from the produce picker no longer waits in To review** ([#81](https://github.com/sabourinj/Basil/issues/81)). A product the apps' produce picker makes, by name or by the PLU code on its sticker, is named from the PLU list and has its PLU as a barcode, so there's nothing to look over. `GET /api/basil/products/recent`, its count and Activity's `needs_review` now leave out any product with a PLU barcode (4 digits, or 5 starting with 9 for organic); one given a PLU later drops off too.

## 0.11.1

- **A recipe imported from a PDF gets its dish photo too.** When Gemini says the finished dish is pictured in an imported PDF (a meal kit's recipe card, say), the apps send the PDF to the new `POST /api/basil/recipes/{id}/picture-from-pdf` (feature `recipe_pdf_picture`), which takes the largest photo embedded in it (or in one page, with `?page=N`), at most 1024 px, as the recipe's picture: a recipe card's dish photo is its biggest. A scanned PDF, one image a page, gives none. Uses pypdf, a new dependency.

## 0.11.0

- **Cooking mode on the shared recipe page is Basil Web's.** It had its own plainer look (a "Step 1 of 4" label, Back and Next text buttons, a drawer of ingredients). It now looks and works like Basil Web's cooking mode: its dark plum, each step under a big numbered badge, round previous and next buttons with a dot per step between them (tap a dot to jump to it), a last "Enjoy your …!" slide, the step following your finger as you swipe, the ingredients sliding up over the step (ticks shared with the card), full screen where the browser allows it, and the same keys (arrows, Home, End, I, Esc).
- **The shared recipe page goes dark with the phone or computer.** When the system is in dark mode, the card takes Basil Web's dark plum (the deep purple background, its surfaces and text, and the green accent on buttons and amounts). It stays light otherwise, and Download PDF always prints light.
- **A recipe imported from a photo or file makes no products.** `POST /api/basil/recipes` takes `"create_products": false`: an ingredient no product matches is kept as a text-only ingredient instead of becoming a new product in stock. A recipe's text-only ingredients are in the new `basil_recipe_text_ingredients` table (migration 9045), read and saved at `GET`/`PUT /api/basil/recipes/{id}/text-ingredients`, and advertised as the `recipe_text_ingredients` feature. No stock is checked for them. Copying a recipe copies them, deleting it deletes them, and the shared recipe page lists them. Import from Grocy leaves the table empty, since grocy's ingredients are all products. Meal ideas still make products for what's missing.
- **Recipe ingredients link to generic products.** An ingredient matching a brand ("Large Brown Eggs") is linked to its generic product (Eggs), so every brand's stock counts for the recipe, and where several products match, a generic one wins.
- **A count reads with its ingredient's word.** "6 tortillas" of a product kept in packs, with no unit for one tortilla, still only checks that a pack is in stock, but now reads "6 tortillas" rather than a bare "6".

## 0.10.2

- **Dashboard Insights understand generic products** ([#72](https://github.com/sabourinj/Basil/issues/72)). A generic product with a minimum (Distilled Water, say) was called out of stock while its brands were on the shelf, and one brand of milk was "due for a restock" right after another brand was bought. What Insights reads below the minimum is now the shopping list's missing products, which count a generic product's brands, and how often something is bought counts its brands together, with what's on hand now.
- **Adding products below their minimum to the shopping list is one setting for the whole household** ([#73](https://github.com/sabourinj/Basil/issues/73)). It was kept per person, so whether a product went on the list depended on who used it up, and no Basil app showed the setting. The admin page's new Shopping list card turns it on and picks the list; after any change to stock or products, whoever makes it, what's below its minimum goes on that list, and a generic product counts its brands' stock. Turning it on adds what's already short. Import from Grocy takes the grocy account's setting, and a server that had it on for someone keeps it on.

## 0.10.1

- **The admin page's Status no longer says Healthy while backups fail.** A last backup that wasn't copied to the cloud target (an expired Google Drive connection, say) is a warning, one that wasn't saved at all needs attention, and no backup for more than twice the schedule's interval (plus a day) is a warning. Each says why, from the backup's own message.

## 0.10.0

- **A device's heartbeat no longer makes the apps reload.** Its write was committed after the database file's modification time had been put back, so `/system/db-changed-time` moved whenever a heartbeat came in a later second than the last real change, and every app polling it reloaded. Putting the time back inside a transaction now waits for the commit ([sabourinj/Basil#51](https://github.com/sabourinj/Basil/issues/51)).
- **GS1 QR and Data Matrix codes find their product** ([sabourinj/Basil#46](https://github.com/sabourinj/Basil/issues/46)). Packages are gaining GS1 Digital Link QR codes and GS1 Data Matrix codes beside their UPCs. Scanning one into any by-barcode route (`GET /api/stock/products/by-barcode/{barcode}` and its add, consume, open, transfer and inventory actions) finds the product whose barcode is the GTIN inside, in whichever form it's stored (UPC-A, its 13-digit EAN form, or 14 digits), so Basil Capture's Data Matrix scans work with no change to it. A Digital Link is read on any domain, the brand's own too; a code whose GTIN fails its check digit, or a marketing QR code, isn't read as one. The catalogs (`/api/basil/barcode-lookup/{barcode}` and `/api/stock/barcodes/external-lookup/{barcode}`) are asked about the GTIN, and a GS1 code saved as a product's barcode is saved as its GTIN. A plain UPC works exactly as before. The by-barcode routes now take a code holding slashes. The reader (`services/gs1.py`) also reads the lot, serial and the expiry, best before, sell by and production dates; basil-web, basil-android and basil-ios carry the same reader, tested against the hub's shared `contract/gs1_cases.json`. Offered as the `gs1_codes` feature. No schema change.
- **The shared recipe page links to Basil's site.** "Made with Basil", "get it for your kitchen" and the logo go to https://sabourinj.github.io/Basil/ rather than the GitHub repository, and a printed card names `sabourinj.github.io/Basil` ([sabourinj/Basil#36](https://github.com/sabourinj/Basil/issues/36)).
- **Cooking mode on the shared recipe page shows its picture**, as Basil Web's does: the left third of the screen, beside the steps, on a wide screen, and a slice behind the header, fading into the page, on a phone.
- **The shared recipe page loads everything from under `/share/`.** Its logo and font come from `/share/assets/logo.png` and `/share/assets/PlusJakartaSans.ttf`, so a proxy such as Cloudflare Access can let only `/share` and `/api` through without a sign-in and the page still shows Basil's logo and type. `/logo.png` and `/assets/fonts/...` stay for the admin page.
- **A printed shared recipe carries a QR code back to it.** Download PDF puts a small QR code, "Scan for this recipe", in the title's corner. It's drawn by the server (`GET /share/{token}/qr.svg`, with segno, already a dependency) for a share that exists only, and points to the server's Public address, or to the address the page was opened at when none is set.

## 0.9.0

- **Movies lookup.** A custom field can look a movie up by its disc's barcode or by a typed title (`GET /api/basil/lookup/movies/{barcode or title}`). A barcode goes to the barcode catalogs (UPCitemdb knows DVDs and Blu-rays best); the shop's title is cleaned up ("The Matrix [10th Anniversary] [Blu-ray] [1999]" is The Matrix, Blu-ray, 1999) and looked up in TMDB when the admin has saved a TMDB key, or else in Wikidata, which needs none, matching on the year when there is one. It fills title, year, format, director, cast (the first five billed), runtime, genre, studio, cover (TMDB's poster, else the catalog's photo), the IMDb ID and a link to its IMDb page. An answer built on TMDB's data carries an `attribution` (TMDB's logo and notice), which TMDB's terms ask apps to show.
- **TMDB key.** The admin page's Product lookup card takes a TMDB API key or read access token (`tmdb_api_key` in `PUT /api/admin/settings`, kept in `data/basil-settings.json`; `BASIL_TMDB_API_KEY` works too). It is never sent to clients. `GET /api/admin/tmdb` says whether there is one, and `/api/system/info` lists the `tmdb` feature while there is, for apps to show TMDB's notice in their About. No schema change ([sabourinj/Basil#38](https://github.com/sabourinj/Basil/issues/38)).
- **Products can be shared with Open Food Facts from Activity review.** An admin sets up one Open Food Facts account for the server on the admin page (a new Open Food Facts card: username, password, contact email, a Staging server switch and Test sign-in), or with `BASIL_OFF_USER_ID`, `BASIL_OFF_PASSWORD` and `BASIL_OFF_CONTACT_EMAIL`. The password is stored on the server only and never returned, logged or sent to a client. With an account, `server.features` lists `off_contribute`. `GET /api/basil/off/products/{id}` says what OFF has for each of the product's barcodes, which fields (name, brands, quantity) and photos (front, ingredients, nutrition) it lacks, and Basil's values for them. `POST /api/basil/off/products/{id}` sends what the person read off the package, with a front photo they took then (required) and their confirmation. It creates products OFF doesn't know and adds missing fields and photos to ones it does, never overwriting what OFF has. `POST /api/basil/off/products/{id}/decline` is "Not this one". Each try (what was sent, when, by whom, how it went) goes in the new `basil_off_contributions` table (migration 9044). The same thing is never sent twice, and after a partial or failed try a retry sends only what's missing. An import from grocy leaves the table empty. Needs Manage on stock ([sabourinj/Basil#31](https://github.com/sabourinj/Basil/issues/31)).
- **One User-Agent for every call to Open Food Facts.** Lookups and contributions send `Basil/<version> (<contact email>)`, as OFF asks, or `Basil/<version> (+https://github.com/sabourinj/Basil)` without an email. UPCitemdb never gets the email ([sabourinj/Basil#49](https://github.com/sabourinj/Basil/issues/49)).
- **The Stock dashboard counts what was shared with Open Food Facts** ([#54](https://github.com/sabourinj/Basil/issues/54)). `/api/basil/dashboard`'s stock section gains a "Shared with Open Food Facts" figure, `off_shared`: the barcodes that got something in the period, beside the period before, with the photos sent and the total in its detail. It's there when the server has an OFF account or has shared before, and counts only the OFF server in use (staging's tries don't count toward production). Basil Web and Basil for Android show it with no change of their own.
- **The apps can credit the outside sources in use.** `GET /api/basil/attributions` lists each one with what Basil has from it, who to credit, its licence and a link, for Settings › About › Attributions: the barcode catalogs that are on (Open Food Facts and Open Products Facts ask for their name, a link and their licence: ODbL, photos CC BY-SA), the databases a custom list's field looks codes up in (Open Library and Google Books, MusicBrainz and the Cover Art Archive, NHTSA's vPIC, Crossref), Gemini while the server has a key, and the school menu services a school uses. A source not in use isn't listed. Offered as the `attributions` feature.

## 0.8.52

- **Recipes can be shared as a public link** ([sabourinj/Basil#36](https://github.com/sabourinj/Basil/issues/36)). `PUT /api/basil/recipes/{id}/share` gives a recipe an unguessable link (the same one each time), `GET` reads it and `DELETE` stops sharing it. Anyone with the link sees the recipe card, with a cooking mode, at `/share/{token}` without signing in; `GET /api/basil/shared/{token}` and its `/picture` answer without a key and show only the recipe itself. Shares are kept in the new `basil_recipe_shares` table (migration 9043), which an import from grocy empties: imported recipes start unshared. Offered as the `recipe_share` feature.
- **A purchase settles its shopping list item.** Buying a product (`POST /api/stock/products/{id}/add`, transaction type purchase) lowers the amount of its not-yet-done shopping list item by what was bought, converted to the item's unit, and ticks it (done) once that's covered, leaving its amount as it was. The item can be the product's own, or else its parent's ("Tortilla Chips" on the list, "Café Style Tortilla Chips" bought). If more than one list has it, a paired Capture's or Bulk panel's own list comes first, then the default list, then the lowest. Undoing the purchase gives the item back what it took off and unticks it if the purchase ticked it. What each purchase did is kept in the new `basil_purchase_list_items` table (migration 9042), which an import from grocy leaves empty. Offered as the `purchase_settles_list` feature, so clients only refresh the list ([sabourinj/Basil#40](https://github.com/sabourinj/Basil/issues/40)).

## 0.8.51

- **Activity filters work like a custom list's.** `GET /api/basil/activity` takes several people (`user`, repeated; `none` for entries with no one, like the school menu sync's) and several devices (`via`, repeated; `via_none=1` for entries with no device); each filter keeps entries matching any of its values. New: `since` and `until` (days, YYYY-MM-DD) and `q`, words to find in what an entry says, its detail, who and the device. Offered as the `activity_filters_2` feature.

## 0.8.50

- **Dashboard insights dig into products instead of reading the tiles back.** For stock, Gemini now also gets what the dashboard doesn't show: spending and price per unit product by product against each one's usual price over the year, the store that was cheapest for it, spending by store, what was thrown out and how long past its date, the biggest purchases, how often things get bought, and what's on hand (due this week, past due, unused for 60 days, below its minimum). It's told not to restate the tiles and charts, and to name products, stores and numbers.

## 0.8.49

- **Activity can be filtered by who did something and by the device it came from.** `GET /api/basil/activity` takes `user=` (a users.id) and `via=` (a device as entries name it, such as "Basil Web" or "Basil Capture · Kitchen"), alongside `sources` and `before`, and lists the choices in its new `people` and `devices`. A filtered page reads back until it has a page of matches, or until it has read 5000 entries: then it can come back short, or empty, with `next` to read on from. Offered as the `activity_filters` feature.
- **Meals the school menu sync adds say so in Activity.** They come from "School menus", with no person, so they can be picked out with the device filter. School meals added before this update say so too.

## 0.8.48

- **Dashboards can show Gemini's insights.** `GET /api/basil/dashboard/insights?section=&days=` sends one section's figures (the same ones the caller's dashboard shows) to Gemini with the server's key, and answers with up to four short sentences, each marked good, bad or neutral. Answers are kept for six hours for the same figures; `refresh=1` asks again. Offered as the `dashboard_insights` feature only when the server has a Gemini key and the user is allowed AI. A Gemini failure answers 424 with `error_message`.

## 0.8.47

- **A new product's stock is no longer due today.** Stock added without a due date, for a product with no default due days (0, what a new product gets), was booked due today, as grocy does; it now never expires. A product's default due days, a freezer's days after freezing and a date the client sends still apply as before.

## 0.8.46

- **A child's school meals can come untagged by default.** Each school's users can each be set to have its meals by default or to usually bring their own (`users_off` in the school's settings, a "has school lunch / brings lunch" choice by each name on the admin page). A meal tagged or untagged on the day keeps that; one left alone follows the default. School meals already eaten keep who had them when the default changes.
- **Recalculating whose turn a chore is needs Edit on Chores.** `POST /api/chores/executions/calculate-next-assignments` checked no access, so View or Edit Own could reshuffle the turns.

## 0.8.45

- **Undo reaches further back, leftovers included** ([sabourinj/Basil#20](https://github.com/sabourinj/Basil/issues/20)). Undoing a leftover's consume (`/api/stock/transactions/{id}/undo` or `/api/stock/bookings/{id}/undo`) un-marks the planned meal that consume marked eaten, and only that one: migration 9041 adds `basil_leftover_meals`, which keeps the consume's transaction with the meal it marked (a row goes when the meal is deleted). Undoing a booking of a leftover that was eaten and deleted since brings the leftover back first, with its old id, from what migration 9036 kept (name, unit, group, picture), at the booking's location, so its history and the meals planned with it find it again; before, the server refused. Activity's stock entries carry `transaction_id`, for Undo from there. Import from Grocy empties `basil_leftover_meals` and `basil_removed_products`: grocy never marks meals from a consume, and what Basil remembered of its own products means nothing to grocy's.

## 0.8.44

- **Leftovers don't wait to be looked over.** A leftover is made from a meal, named after it and deleted once it's eaten, so Recently added (`/api/basil/products/recent` and its count) leaves it out, as it does parent products, and Activity shows it as created without To review. One marked a leftover later drops off too.

## 0.8.43

- **Stock's view follows the person**, as Plan's days and each custom list's view do: `/api/basil/me/views` has `stock_view`, `list`, `grid` or `tiles` (null for the apps' default, grid), saved with a PUT like the others. Migration 9040 adds `basil_user_preferences.stock_view`. The apps show Stock as rows, cards or tiles from Basil Web 0.5.123.

## 0.8.42

- **A meal plan entry's Instructions, AI Generated and Picture are columns**: `meal_plan.instructions`, `ai_generated` (0 or 1) and `picture_file_name` (a file in the `userfiles` group, as `recipes.picture_file_name` names one in `recipepictures`). `/api/system/info` lists `meal_fields`, and the apps that know it plan a meal idea's steps, picture and AI mark in them, and no longer make the meal plan custom fields on a new server. Migration 9039 copies what the Instructions, AI Generated and Picture custom fields hold into the columns, matching them by name or caption as 9003 and 9009 did for products; the fields and their values stay. Import from Grocy fills the columns from grocy's fields the same way. A leftover eaten and deleted gives its planned meals its picture through the column now. Import from Grocy also reads a picture field's stored file name up to its `_` rather than decoding the whole value, so a name whose base64 has no padding is found.

## 0.8.41

- **AI assistants can use Basil.** `/mcp` is a [Model Context Protocol](https://modelcontextprotocol.io) server (Streamable HTTP, stateless, tools only) that Claude Code, Claude Desktop and other MCP clients connect to with an API key, sent as `Authorization: Bearer <key>` or `GROCY-API-KEY`. Its 19 tools read stock, what's expiring, the shopping lists, the meal plan, recipes, chores and Activity, and use and add stock (and undo it), put things on a list and check them off, plan meals and mark them done, put a recipe's missing ingredients on the list, and check off chores. They take names: part of one to read, a whole name or an id to change anything, and a name that fits several products lists them with their ids. Changes go through the same code as the grocy routes the apps call, as the key's user with their module levels, so Activity shows them as that person's, connected through the key's name. Feature `mcp`. Claude on the web and phones needs OAuth, which this doesn't have yet.

## 0.8.40

- **Mine is called Edit Own.** The admin page's Users card names the level Edit Own, and every row lines up its None, View, Edit Own, Edit and Manage in the same columns; a module without the level, and Set all, shows N/A in that column. The API still sends and takes `mine`.

## 0.8.39

- **Mine, a module level between View and Edit**, on Chores and the custom lists. On Chores, someone with Mine sees every chore, checks off (now or at a time) the ones assigned to them, as themselves, and undoes their own check-offs; skipping and setting chores up are refused. On a list, they change the items one of its people fields names them on (their fields, label codes and log entries) but not who those fields name, and add or delete nothing; on a list without a people field Mine is View. The admin page's Users card offers it on those rows. `/api/system/info` lists `access_mine`; `/api/basil/me/modules?mine=1` says `mine`, and without `?mine=1` it says `view`, since apps from before don't know the level. Migration 9038 rebuilds `basil_module_access` to allow it, keeping every row. grocy has no such level, so Import from Grocy gives nobody Mine: imported users keep the levels their grocy permissions give.
- **The admin page's users lose their Service chip.** Service accounts have their own heading now, so the chip said nothing new.

## 0.8.38

- **Products may share a name.** Two brands' "Black Cherry Yogurt" can both be products now; their barcodes (and brands) tell them apart. grocy kept product names unique, and so did basil-server until now. Migration 9037 rebuilds `products` without that rule, keeping every product's id, barcodes, triggers and the next id, as 9017 did for chores. `/api/system/info` lists `duplicate_names` so the apps stop refusing a name that's taken; on grocy they still do. A barcode lookup whose catalog name another product already has now creates the product instead of failing. Grocy's import brings unique names, so it has nothing to fill.

## 0.8.37

- **A leftover's history outlives it.** The apps delete a leftover once it's all eaten, and grocy's delete took the leftover's stock log with it: Activity lost its "Added" and "Used" lines, and the dashboard stopped counting it as finished or thrown out. A leftover's stock log now stays (any other product's goes as before), and Activity and the dashboard still name it. Undoing one of its bookings says the product was deleted. Migration 9036 keeps a deleted product's name, unit, group and picture in `basil_removed_products`.
- **A planned leftover keeps its picture once the leftover is gone.** Deleting a leftover with a picture copies it into the Picture field of the meals it was planned for (notes linked to it, or named after it) that have no picture of their own.

## 0.8.36

- **The API description is valid OpenAPI again.** `GET /api/basil/dashboard` listed `days` and `to` twice, and `GET /api/basil/recipes/amount-checks` listed `recipe_id` twice, which OpenAPI forbids, so tools that check the document refused it. Each is listed once now, with its description.

## 0.8.35

- **Tidier menus on the admin page.** The dropdowns draw their own arrow, set in from the rounded end, instead of the browser's, which ignored the padding and sat jammed against the edge.

## 0.8.34

- **A planned leftover is done once it's eaten.** The apps plan a leftover as a note linked to its product (the note's `product_id`). Consuming a leftover product, by its id or by scanning its label, marks the first meal it's planned for that is today or earlier and not done yet as done. Throwing it out (`spoiled`) doesn't. A leftover put on the plan as a product counts too. The note keeps its name once the leftover is all eaten and deleted.

## 0.8.33

- **Chore executions can be removed.** `POST /api/basil/chores/executions/delete` with `{"execution_ids": [...]}` (at most 5000 at a time) takes executions out of the chore log for good, for someone with Manage on chores. Grocy can only undo one, which leaves it in the log and in Activity marked undone; this is for ones that should never have been logged, such as an automation marking a chore done on every sensor report. Ones not in the log are skipped, and each chore's next turn is worked out again. Feature `chore_log_delete`.

## 0.8.32

- **Activity.** `GET /api/basil/activity` is what's happened across the household, newest first: stock added, used, thrown out, opened, moved, corrected and edited; new products (with whether they still need a look on Recently added, parents left out); items put on shopping lists, and lists made; recipes added, cooked and asked for; meals planned; chores done, skipped and added; each custom entity's items and log entries; and for admins, people added, API keys made, devices paired and sign-ins. Each entry says what happened in words the apps show as they are ("Added Milk", "2 Pieces · Fridge"), when, who and how they were connected ("Basil Capture · Kitchen", "Basil Web"). Someone sees the modules they manage, and an admin everything; someone who manages nothing is refused. `sources` picks which to show, and pages run back in time with `before`. Feature `activity`.
- **Who added it, and how.** Migration 9035 adds `basil_activity_origin`: from now on the server notes who added each row Activity reads, and how they were connected, so Activity can say it. Rows from before show who only where the table itself kept it (stock and chores).

## 0.8.31

- **Recently added leaves out parent products.** A product with `no_own_stock` set (a parent, a heading over its children) no longer waits to be looked over: `GET /api/basil/products/recent` and its count both skip it, so the list and the menu's number agree. One made a parent later drops off; should it stop being one before anyone looked it over, it's back. Nothing changes for the apps: they show what the server sends.

## 0.8.30

- **Recently added.** Every new product waits on a list until someone with Manage on stock (or an admin) has looked it over, so bad data from scans, AI and Basil Bulk gets noticed, and so does what the rest of the household added. `GET /api/basil/products/recent` gives the products waiting, newest first, with when each was made, who made it and how they were connected (`created_via`: "Basil Capture · Kitchen", "Basil Bulk · Garage", a phone's key name, "Basil Web"). `GET /api/basil/products/recent/count` is the number for the menu. `POST /api/basil/products/recent/reviewed` with `{"product_ids": [...]}` or `{"all": true}` takes them off the list for everyone. Migration 9034 adds `basil_product_review`, filled by a trigger however a product is made; products made in the 30 days before it wait for review, older ones count as looked over, and Import from Grocy does the same. Feature `product_review`.

## 0.8.29

- **Basil Bulk reads its whole list in one request.** `GET /api/basil/bulk` gives the active products marked Bulk, by name, each with its stock amount, stock unit (singular and plural) and minimum stock: a few KB in place of paging through every product and then asking about each bulk one. Needs View on stock; a paired panel's own key works. Feature `bulk_items`.
- `/api/system/info` reports this version again: it had stayed at 0.8.24 since that release.

## 0.8.28

- **A shopping list note can have a product group and a store.** `shopping_list.product_group_id` and `shopping_location_id` (migration 9033) say where a note (no product) files and which store it comes from, as a product's own would; a product's row goes by its product's. Deleting the group or store leaves the note filed under nothing. Feature `shopping_note_details`.

## 0.8.27

- **Recipe requests name people as the apps do elsewhere.** `by` gives each person's first name, with their last initial (Sam K.) when two of the household's people share it, or the full last name when that clashes too, as Chores and People fields name them. Before, it gave display names (first and last).
- **Admin page: My Account has no chip, and Database shows its last backup** ("Last backup Dec 23", amber if it failed, "No backups yet" before the first), instead of Configured or Not configured.

## 0.8.26

- **The admin page's folded cards say whether they're set up.** Each one shows a chip, Configured in blue or Not configured in amber, in place of its summary line; hover it for the detail (the key in use, the broker, the lookup sources). My Account counts as configured once the default password is changed, and Database once automatic backups are on. Accounts shows a chip each for people, service accounts and keys.

## 0.8.25

- **Recipe requests.** Anyone who can see the recipes can ask for one to be made, once each: `PUT /api/basil/recipes/{id}/request` asks, `DELETE` takes back one's own, and `GET /api/basil/recipes/requests` lists the requested recipes, most wanted first, with how many asked, who else did, and whether the caller did. A recipe's requests stay until one of its meal plan entries is marked done, however it's marked (a trigger clears them, migration 9032); deleting the recipe or the person takes theirs along. Feature `recipe_requests`.

## 0.8.24

- **People fields work for everyone, not just admins.** `GET /api/users` lists the household's people to anyone signed in, as People fields on custom lists, a chore's assignee and Chores by person need. Before, it asked for grocy's `USERS_READ`, which module levels never give, so non-admins got an empty list. `?include_service=1` (service accounts too) and adding, changing or deleting people stay an admin's (sabourinj/Basil#13).

## 0.8.23

- **Each card on the admin page leads with an icon** of what it's about, in Basil green: Status, Accounts, Intelligence, Product lookup, My Account, Devices, Label printer, School menu, MQTT broker, Database and Import from Grocy. The Database page's Tables and SQL cards have one too.

## 0.8.22

- **Adding many products to the shopping list leaves off Do Not Buy.** `POST /api/stock/shoppinglist/add-missing-products`, `add-overdue-products` and `add-expired-products` skip a product marked Do Not Buy, as Basil Web and Android already did, so another grocy app pointed at Basil Server (such as Home Assistant's grocy integration) no longer puts it back on the list. Adding one on its own with `add-product` still works (sabourinj/Basil#8).

## 0.8.21

- **The admin page's Users card is Accounts, and Account is My Account.** Accounts has **New service** beside New user: give a device or integration a name, such as Home Assistant, and it's made a service account (no password anyone needs) and opened so its API key can be made. It replaces the Service switch on each account. **AI** is **AI Access**.
- **Device Config** links to a device's own page: where its heartbeat says it is (`admin_url`), or else port 8088 at the hostname it paired with, e.g. `http://basil-capture-pi:8088/`. Not where its heartbeat comes from, which in Docker is the bridge's address. (Replaces 0.8.19's Its page.)
- **A device's shopping list is picked by name** from the household's lists, rather than typed as an id.
- **A Capture's settings drop Mark consumed items as spoiled, Amount per scan and Amount added to the list.** Capture's own Discard mode marks a scan spoiled, so saving turns the server's setting off; the amounts keep what's saved (1 unless changed).
- **A Capture's Display button is gone**: the Indicator's `topic_prefix` is the MQTT topic prefix its settings already show.

## 0.8.20

- **Servings no longer multiply bulk items into packs and bags.** A recipe made from a meal idea put a count with no unit ("2 eggs", "6 nuggets", "2 slices of bread") in the product's stock unit, so it read as 2 packs of eggs, and 4 servings made 8 packs. Cooking it then used up every pack in stock. Now a count goes in the product's unit for one piece: Piece, Item or Each, a unit named for the thing (Egg, Nugget), or its consume unit when that's smaller than the stock unit (a Slice of a Loaf). A product with none of these only checks that some is in stock, showing the count as written. A new product made from a count is made in pieces.
- **An ingredient that only checks some is in stock wants one of its unit, whatever the servings.** grocy's view had it missing the scaled amount, so "2 slices" of a loaf cooked for 4 put 4 loaves on the shopping list (migration 9031).
- **Missing to list adds whole packs.** What a recipe is missing goes on the shopping list rounded up to a whole purchase unit: 0.4 of a loaf is a loaf, and 250 g of flour bought in 1 kg bags is a bag.
- **Amounts that look like the wrong unit are asked about.** `GET /api/basil/recipes/amount-checks` (`?recipe_id=` for one recipe) lists ingredient rows to check. "piece": a whole number of the stock unit where the product has a unit for one piece (2 Packs of eggs). "bulk": 2 or more Bags or Loaves of a product with no such unit. `POST /api/basil/recipes/amount-checks/{recipe_pos_id}` with `{"action": "fix"}` changes the row as the check says, or with `"keep"` leaves it and stops asking (`recipes_pos.amount_checked`). Needs Edit on Recipes (feature `recipe_amount_checks`, services/recipe_amounts.py).

## 0.8.19

- **A used-up label says so.** Consuming, opening or moving a specific stock entry (a per-unit label's Grocycode, or a picked entry) that's no longer in stock is refused with "That item isn't in stock any more: it was used up or removed", and asking for more than it holds with "That item only has 1 left", as grocy refuses. Before, it booked nothing and Basil Capture said "No transaction was found by the given transaction id".
- **A done school meal's kids are settled.** `PUT /api/basil/school-meals/{id}/kids` refuses once the meal is done (its time has passed), so who had it can't change afterwards (sabourinj/Basil#7).
- **The admin page links to each device's own page.** A device's heartbeat may send `admin_url`; otherwise the server notes the home-network address it came from, and Devices shows **Its page** at port 8088 there (Capture's and Bulk's default).
- **The admin page lists service accounts apart from people**, under their own heading after the household's people, and the Users summary counts each ("2 people · 1 service account").
- **Home Assistant's certificate folder is `/ssl` on every system**, so a server run on Windows no longer looks for `\ssl` (sabourinj/Basil#5). The TLS tests stop the server the Windows way there.

## 0.8.18

- **A chore can be paused for a stretch of days**, such as packing school snacks over a holiday break. `chores.paused_from` (none: from now) and `chores.paused_until`, dates, set with `PUT /api/objects/chores/{id}` (Manage on Chores), and taken off by setting both to null (migration 9030, feature `chore_pause`). While a chore is paused, or once its pause has begun, a due date on or before its last day moves to the first one its schedule has after it: the next of its weekdays, its day of the month or of the year, or the day after for the rest. So a school-day chore isn't due or overdue all through the break and picks up again the day school does. `GET /api/chores` says `paused_from`, `paused_until` (until the pause has ended) and `is_paused` (while it's on); grocy's own view is kept as `chores_schedule`.

## 0.8.17

- **Dashboards have a level of their own**, like every other module: the admin page's Access lists **Dashboards** with None, View, Edit and Manage. None hides Dashboards in every app and `GET /api/basil/dashboard` refuses with a 403; any other level shows it (they're the same here, since Dashboards only shows figures). Each section on it still needs View on its own module, as before. Everyone starts at Edit, so nothing changes until an admin sets it; `GET /api/basil/me/modules` has `dashboards`.

## 0.8.16

- **Dashboards.** `GET /api/basil/dashboard?days=30` (feature `dashboards`): over the last 7, 30 or 90 days or a year, stock's Spent, Thrown out (share and money), Used in time, Bought and Used, each beside the period of the same length just before and saying which way is better, with charts by day, week or month, spending by product group, and what was thrown out most.
- **A custom list can show on Dashboards.** `userentities.show_on_dashboard` (migration 9028), off by default: turned on, Dashboards gets a section for it with the items added, each Log field's total by person and over time, and counts by its pick-from-a-list fields. Stock shows only to people who can view it, and a list only to people who can view that list; service accounts aren't listed as people.

## 0.8.15

- **Plan's Days to show follows the person.** `/api/basil/me/views` has `plan_days`: 1, 3, 5 or 7, or null for the apps' default (migration 9029). Set on one phone or browser, it's the same on all of them, like Stock's sort and Chores' view. A server that returns no `plan_days` doesn't keep it, so the apps keep their own.
- **Google Drive backups go in Basil/Backup**: a Backup folder inside a Basil folder at the top of the Drive, rather than "Basil backups" at the top. The old folder moves there with its backups at the next backup or connection test, so they're still pruned. (The server sees only the folders it made, so a Basil folder made by hand in Drive isn't used: it makes its own.) A WebDAV target goes where its address says, as before.

## 0.8.14

- **People fields.** A custom field can be of type `user`: its value is the ids of one or more of the household's users, comma-separated (`"1,3"`), so an item names who it belongs to by who they are rather than by a name typed in. The server checks that each id is a user, a deleted user is taken out of every such field, and `GET /api/system/info` lists the feature as `user_fields`. It's the groundwork for someday limiting what each person sees.
- **A field changed into a people field keeps what it held where it can.** Each value is split into names ("Ana, Ben", "Ana and Ben") and each matched to a person by first name, username, last name or full name; a name that matches no one, or more than one, is dropped. `GET /api/basil/userfields/{id}/as-people` says beforehand how many items would keep someone and which names match no one. Changed back to text or a list, the field holds the people's names.
- **Meal periods can stop being suggested.** `meal_plan_sections.suggest` (migration 9027, feature `meal_suggest`), on by default: turned off, the apps offer no chip to add to that meal when it's open on Plan, and don't pick it for the leftovers and What can I make? cards. For snacks, desserts or the kids' meals, planned now and then.
- **A custom list can turn label printing off.** `userentities.print_labels` (migration 9027, feature `label_switch`), on by default: turned off, the apps offer no Print label on its items, and `GET /api/basil/items/{id}/printlabel` refuses with a 400.

## 0.8.13

- **Service accounts.** On the admin page's Users card, each user's Access has a **Service** switch, for a device or integration (a scanner, Home Assistant) rather than a person. A service account signs in and works as before, but isn't listed among the household's people: `GET /api/users` leaves it out (so no app offers it for chores, Act as and the like), as do a Log field's people and the school menu's users. `?include_service=1` lists it too, as the admin page does. Migration 9026 adds `users.service`; `GET`/`PUT /api/admin/users/{id}/modules` read and set `service`.

## 0.8.12

- **Backups**, on the admin page's Database card (admins only). **Export** downloads one zip with the database, copied with SQLite's backup API while the server keeps running, and every picture and file. The server's own settings file isn't in it, since it holds keys and passwords for other services.
- **Restore from a file** replaces everything with a backup: an exported zip, or a bare `grocy.db` from Basil or grocy. It's checked first (grocy's tables, SQLite's integrity check, not from a newer server), brought up to date with the migrations, and what was here is saved as `backups/before-restore-<time>/` before it's put in place. Nothing restarts, and the admin who restores stays signed in.
- **Automatic backups**, every day or week at a set time, saved in the data folder's `backups/` keeping the last N, and optionally copied to **Google Drive** (with your own Google OAuth client, connected by entering a code at google.com/device) or a **WebDAV** folder (Nextcloud, a NAS and the like), keeping the last N there too. **Back up now** makes one at once. The card shows how the last one went and when the next is due, and lists the saved backups to download, restore or delete, including the copies saved before a restore or an Import from Grocy.
- New admin routes under `/api/admin/backups`; `GET /api/admin/database`'s `backups` now lists the saved zips too.

## 0.8.11

- On a **Log field**, only someone who **manages** the list logs for someone else, or for no one, and deletes others' entries. With edit access you log for yourself and delete only your own entries; the server refuses the rest. `GET /api/basil/field-log/{entity}` says which with `manage`, so the apps show a name picker only to managers.

## 0.8.10

- **Recipes keep their instructions as steps** (migration 9023), for the apps' new cooking mode, which shows one step at a time. `GET /api/basil/recipes/{id}/steps` gives them as a list, and `PUT` with `{"steps": [...]}` saves them. They're written into the recipe's description too, as a numbered list, so grocy still shows the instructions. A recipe with no steps saved yet, or whose description was edited on grocy's own page since, has its steps read from the description, one per paragraph or line. Copying a recipe copies its steps.
- **A meal idea becomes a real recipe.** `POST /api/basil/recipes` takes an idea's name, servings, steps and ingredients (with amounts and units) and makes the recipe, each ingredient on the household's product of that name, so Recipes shows what's in stock and what's missing. An ingredient in a unit its product doesn't convert to ("2 cloves") is shown as written and only checked to be in stock; if it's missing, one of the product's own unit goes on the shopping list. One that matches no product becomes a new product, in your default location and unit, so it shows as missing and can go on the shopping list; pantry staples and water that match none are left out.
- Servers that have this list `recipe_steps` in `/api/system/info`.
- **Fixed:** adding a recipe's missing ingredients to the shopping list failed when one of them was set to only check that some is in stock.

## 0.8.9

- **Log fields** on custom lists, for things that add up over time, like minutes a kid read or how often a tool is used. A Log is a number field that keeps each entry with **who, when and how much**, and the field's value is the total, so grocy and other apps still see a number. Make one by giving a number field a `log` setting, `{"unit": "minutes", "step": 20}`: what an entry counts, and how much one tap logs (migration 9024).
- A number field made into a Log keeps what each item held, as a first entry with no one's name on it.
- `GET /api/basil/field-log/{entity}` lists a list's log fields, its people and their entries (of one item with `object_id`, or since a date with `since`), and who's asking (`me`). `POST /api/basil/field-log` logs an entry: the step for the caller unless `amount` and `user_id` say otherwise. `DELETE /api/basil/field-log/{entry}` deletes one logged by mistake. Each answers with the item's new total. Viewing needs View on the list, logging Edit. Feature `field_log`.
- Deleting an item or a field deletes its entries.
- A recipe no longer counts a **checked-off** shopping list item as on your list, so it stops saying "Missing 1, on your list" for something you've already crossed off (and for a recipe that nests it). Grocy's recipe view counted every row on the list (migration 9025).

## 0.8.8

- **Store labels scan to their product.** A deli, meat or bakery counter prints a new barcode on each package, with its price or weight inside, so before this every package looked like a new product. Now scanning any package finds the product that has another package's barcode, by the item number they share; the price or weight inside isn't used. Two layouts are read, the US standards: UPC-A starting with 2 (the 2 and the 5-digit item number, as in **216382**322269), also when a scanner sends it with a leading 0, and EAN-13 starting with 20 to 29 (the first 7 digits, as in **2075124**005499). The check digit must be right; other barcodes still match exactly. The by-barcode actions (add, consume, open, transfer, inventory) find the product the same way.
- These labels aren't sent to the public catalogs (`/api/basil/barcode-lookup` says it's a store's own label, grocy's external lookup finds nothing, and a custom field's Products lookup isn't asked), since only the store knows them.
- A product can't take a barcode whose item already belongs to another product, so every package of an item scans to one product.
- Servers that have this list `variable_measure` in `/api/system/info`.
- On the admin page, each user's **number of API keys is a chip** beside their other chips (blue, or an outline for No keys), instead of grey text under their name.
- **School meals are marked done on their own** once they're eaten: when their meal's time has passed (or, for a meal with no time, once the day is over). The meal plan says so whenever it's read.
- **Several schools.** The School menu card has a tab for each school and **+ Add a school**, for kids at different schools. Each school puts its meals in its own meals (a meal can belong to only one school), and syncs on its own: one school failing doesn't stop the others, and the status names the one that failed. `GET` and `PUT /api/admin/school-menu` take and give `schools`; the single-school body still works.
- **Who eats at each school.** Tick the users who eat at a school (migration 9022), and its meals on the plan come tagged with them, as `basil_school_kids` (`id`, `name`, `on`). Untag a kid for a day, say when they bring lunch from home, with `PUT /api/basil/school-meals/{id}/kids` `{"kids": [ids]}`.
- A Nutrislice week that isn't published yet, as over a break, is skipped instead of failing the whole sync.

## 0.8.7

- **More school menu services.** The School menu card now asks which service the school's menu is on: MealViewer as before, **Nutrislice** (give the school's menu page, e.g. `https://example.nutrislice.com/menu/example-elementary/lunch`), **SchoolCafé** (the district's page or short name, e.g. `EXAMPLEISD`, and the school's name as SchoolCafé lists it), **Health-e Pro** (the menu's page on menus.healthepro.com), or **a calendar link (.ics)** that many districts publish, often a Google Calendar. The school's breakfast and lunch menus are both found from one address. The server looks up the school once, when you save.
- Each service's own kinds of item (Entree, Veggies, Lunch Entree) are listed to tick, as with MealViewer. A calendar has none, so its dishes all show, less sides recognized by name ("Chocolate Milk", "Glazed Carrots"); headers such as "Choice of Entrée" or "On the side", "or", emoji and long notes are dropped, a dish wrapped onto a second line is joined, and "No School" is a day off.
- SchoolCafé doesn't tell a holiday from a week it hasn't published yet, so a day it sends empty is left alone rather than taken for a day off.
- LINQ Connect isn't offered: its menu service turns away anything that isn't a web browser.
- More kinds of item are taken for sides by default: any with a word such as Veggies, Juice, Fruits, Condiments or Dessert in it, e.g. "Variety of 100% Fruit Juice".
- On the card, **Lunch goes in** and **Breakfast goes in** have their own row under the school.
- `GET /api/admin/school-menu` also lists the services; `PUT` takes `service` and `building`, and `GET /api/admin/school-menu/types` takes `service`, `school` and `building`. Sync results say the `service`.

## 0.8.6

- **School meals stay on the school's day.** Each meal plan row now says `basil_school`: true for the school menu's own, so the apps can show it with a school icon. Moving one to another day or meal is refused (409), since the school sets the schedule.
- **Hide a school meal for a day** instead of deleting it: delete it as usual and the server remembers it's hidden (migration 9021), so it isn't added back. `GET /api/basil/school-meals/hidden` lists the hidden ones, and `POST /api/basil/school-meals/show` puts one back, with whatever the school serves that day by then. A hidden day that becomes a day off isn't offered. Feature `school_meals`.
- Editing a school meal's note still makes it yours, as before.

## 0.8.5

- **School menu**: a new admin card puts each school day's lunch in the meal plan, from the school's menu on MealViewer (schools.mealviewer.com). Give the school's MealViewer page, e.g. `https://schools.mealviewer.com/school/ExampleElementary`, and choose the meal it goes in, such as Kids Lunch; breakfast can go in a meal too.
- A day's note is just the meal itself, such as "Chicken Fingers" or "Cheese Pizza / Pepperoni Pizza", not every side. MealViewer has no main-dish flag and each district names its own kinds of item, so the card lists the kinds the school's next four weeks use, each with a few of its dishes, to tick the ones to show. Until you choose, everything that isn't a side (vegetables, fruit, milk and the like) shows.
- Days off are skipped: MealViewer lists them as a placeholder such as "Winter Break" or "No Breakfast/Lunch".
- The server looks two weeks ahead every 6 hours, and when you save; **Sync now** does it at once, and the card says how the last one went. A lunch goes only in a meal with nothing else planned that day, so a lunch packed from home stays. When the menu changes, the server's own notes change with it, and a day that becomes a day off loses its note. A lunch you edit, move or delete is yours: it's left alone, and a deleted one isn't added back (migration 9020 remembers which are the server's).
- New admin routes: `GET`/`PUT /api/admin/school-menu`, `GET /api/admin/school-menu/types` and `POST /api/admin/school-menu/sync`.

## 0.8.4

- The admin page's Unknown barcodes card is now called **Product lookup**. The message an app shows when lookup is off, and a custom field's Products lookup, point to it by its new name.
- The Label printer card links to the brotherql_grocylabels label printer service, and the MQTT broker card to Home Assistant's Mosquitto add-on.
- The Label printer card's **Print a test label** sits next to Save.
- The Account card reads top to bottom: who you're signed in as with Sign out beside it, then Change password with the current password, the new one twice, and its button last.

## 0.8.3

- **Tasks are gone; Chores do the job.** Updating removes grocy's Tasks from this server (migration 9019): the tasks and task categories, any custom fields on them, their permissions and settings, and Tasks in the admin page's Access list. Anything already in Tasks is deleted, so move it to Chores first if you need it. The `/tasks` routes now answer 404, and `FEATURE_FLAG_TASKS` is always off, so the apps hide Tasks.
- **Import from Grocy leaves tasks behind and says so.** The check before an import tells you how many tasks grocy has that won't be copied, and the notes afterwards count them. Only the permissions Basil still has are copied, which also stops imported battery permissions pointing at rows that no longer exist.

## 0.8.2

- **A custom list can leave item codes off its cards.** Each list has a new setting, `codes_on_cards` (migration 9018), that Basil Web and the Android app show as "Show codes on cards" next to the code prefix. Turned off, the list, grid and tile views no longer show each item's code; the item's own page and its label still do, and scanning or searching a code still finds the item. Lists start with it on, including lists brought in by Import from Grocy, so nothing changes until it's turned off. Servers that have it list `codes_on_cards` in `/api/system/info`.

## 0.8.1

- **The API is documented.** `/api/openapi/specification` now describes this server's whole API as OpenAPI 3.1: the grocy routes it serves (less the ones it doesn't, and the equipment and batteries it dropped), plus Basil's own under `/api/basil` and `/api/admin`, with every request and response, its errors, and sign-in by API key or session. It imports into Swagger, SwaggerHub and Postman, and is published at https://sabourinj.github.io/Basil/api/. Nothing a route accepts or answers has changed.
- The tests now check every answer from Basil's own routes against that description, so it stays right.

## 0.8.0

- **A new Users card on the admin page.** Each person is one row with their photo (or initials), name, username and tags for admin, scan only and AI. Open someone to change everything about them in one place: photo, first and last name, username, password, Admin / Scan only / AI switches, module access as None, View, Edit or Manage (with Set all), and their API keys. People are listed by name.
- Each user can have a profile photo and a first and last name, set from the admin page. Changing a password keeps the photo.
- Sign-in ignores capitals in the username (passwords still have to match exactly), so a username can be an email address. A username that differs from someone else's only by capitals is refused. Two such accounts made before this still sign in with their exact spelling.
- Two chores can share a name, so the same chore can be set up once per person (migration 9017). Each keeps its own schedule and history.
- A custom list's code prefix can't change once labels with it are out, since they would stop matching.
- Items added to a list before it had a code prefix get the next numbers, in the order they were added (migration 9016).
- Admin page layout: on a wide screen, Status, devices and data are on the left, and people (Users, Intelligence, Unknown barcodes, Account) on the right. Unknown barcodes sits under Intelligence.

## 0.7.2

- Book lookups find more covers. When Open Library has the book but no cover for that edition, the cover comes from the one Open Library keeps for the book as a whole (its work), then from Google Books, then from the barcode catalogs (UPCitemdb lists many books with covers). These are asked only while the cover is missing, and the catalogs only while one is turned on. The first database that knows the book still gives its details; the later ones only fill what it left empty.

## 0.7.1

- The admin page no longer spells out each user's access under their name. Open their Access section to see and change it; the admin and AI tags still show beside the name.

## 0.7.0

- **Item labels for custom lists, library style.** Each item can carry a code of its own, so two copies of the same book can be told apart. Give a list a code prefix such as BK and its new items are numbered BK-0001, BK-0002 and so on. Any item can take a pre-printed sticker's code instead.
- Tick "Print on label" on a list's fields to choose what its labels show: the first ticked field is the label's name, the rest print as smaller lines under it. Labels print through the label printer webhook, with the item's code as a 2D code and as readable text (the Brother QL labels add-on prints that text from its next version).
- Scanning an item's label finds it, whichever list it's in. Apps get each item's code with the list, and new API under /api/basil/items.
- Import from Grocy: grocy has no item codes, so imported lists and fields start without them. Batteries turned into items keep their grocy label's code (grcy:b:...), so old battery stickers still scan.

## 0.6.10

- A new custom entity is admin-only to start with: everyone else gets None on it until an admin gives them access on the admin page. Entities that already exist keep the access they have.

## 0.6.9

- The admin page's footer is just the credit line now; the note on where Basil came from is gone.

## 0.6.8

- **Equipment and batteries are custom lists now.** Basil drops grocy's equipment and batteries. Anything already there moves on update: equipment becomes the custom entity Equipment (name, description, and the manual as a file field), and batteries become Batteries (name, description, used in, charge interval, last charged, and how many times it was charged). Their custom fields move with them.
- A battery with a charge interval also gets a chore, "Charge <name>", due that many days after its last charge.
- Import from Grocy converts grocy's equipment and batteries the same way, manuals included. Its check says beforehand how many there are and what they'll become.
- Equipment and Batteries are gone from each user's access and the admin page's database list. Basil Server tells apps that know grocy that it has neither, so they hide them.

## 0.6.7

- How each person likes their lists shown now follows them to every Basil app: Stock's sort, Chores by when or by person, Chores' My turn filter, and each custom list's list, grid or tiles view. Basil Web and the Android app use it next; until then each device keeps its own.
- Import from Grocy starts everyone on the defaults. A user who's already here keeps theirs, and a custom list's view carries over when grocy has a list of the same name.

## 0.6.6

- A custom field can offer a barcode scan, and can look its code up in a public database to fill in the entry's other fields: books by ISBN (Open Library, then Google Books), music by barcode (MusicBrainz, with covers), vehicles by VIN (NHTSA), products by UPC or EAN (the Unknown barcodes catalogs) and papers by DOI (Crossref). Only the code is sent. Basil Web and the Android app add the settings and the scan button next.
- Fields imported from Grocy start with neither setting.

## 0.6.5

- On a wide screen the admin page uses two columns: status, users and your account on the left; devices, data and barcode catalogs on the right.
- Each user's access is now a fold, like their API keys, and every change saves as you make it.
- Set password sits to the right of the user's name, and Delete is a trash icon beside it, as in Basil Web.
- Once the public address is saved it folds away under Status, showing the address.

## 0.6.4

- **Notices pop up at the bottom.** The admin page's messages (saved, an error, someone made an admin) now appear
  over the bottom of the screen and go by themselves, like the Android app's, instead of scrolling the page back
  to the top while you're working further down. Tap one to close it sooner.

## 0.6.3

- **Users' access stays current.** A list added or deleted in Basil Web while the admin page was open kept its old
  place in each user's Access until the page was reloaded. The admin page now reloads Users when you come back to
  its tab, unless an Access panel or password form is open there.

## 0.6.2

- **Each user's start screen follows them.** A user can pick the screen Basil Web and the Android app open to, such
  as Chores or one of their own lists, and every device they sign in on starts there. It's a new column in the
  per-user preferences table (migration 9011). Import from Grocy keeps the start screen of a user whose name
  already exists here, since grocy has nothing like it.

## 0.6.1

- **Choose the barcode catalogs and their order.** The admin page's Unknown barcodes card lists Open Food Facts,
  Open Products Facts and UPCitemdb, each with its own switch. Drag one by its handle, or focus the handle and use
  the up and down arrow keys, to change the order they're asked in; the first that knows a barcode wins. An
  existing server keeps its setting: on means every catalog on in the old order, off means every one off. Basil
  Web and the Android app need no update.

## 0.6.0

- **Each user's menu order follows them.** In Basil Web and the Android app, tap and hold a menu item to arrange
  the menu. Basil Server keeps each user's order, so every device they sign in on shows it. It's in a new table
  of per-user preferences (migration 9010). Import from Grocy keeps the order of a user whose name already exists
  here, since grocy has nothing like it.

## 0.5.4

- **Where Basil came from:** the admin page's credit adds that Basil grew from Basil v1, a 2010 hobby project, and
  grocy, which revitalized it as this advanced version.

## 0.5.3

- **API keys are under their user.** Each user in the Users card has an "API keys" section that folds open, with
  their keys and a Create key of its own. The separate API Keys card is gone.

## 0.5.2

- **Rename a key** with the new Rename button under API Keys.
- **Phones name their own key.** A phone paired from Basil Web's Connect a phone sends its name, so its key reads
  "Pixel 8" instead of "Phone · 12/19/2026". A name you typed is kept.
- **A Status card** heads the admin page, with one colored line for the server's health: green when all is well,
  amber for a warning such as HTTPS being off, red for a problem such as the default password still in use.
- **The cards are reordered:** Users, API Keys and Intelligence (the Gemini card, renamed), then Devices, Label
  printer and MQTT broker.
- **Import from Grocy is a button in the Database card**, no longer a card of its own. It opens the same wizard.

## 0.5.1

- **API keys are shown by their last four characters** (\*\*\*\*1a2b), as the Basil apps show the key they use, so
  you can tell which key a phone or device has. They showed the first six before.

## 0.5.0

- **More fields are Basil Server's own.** Products have **Parent product** and **Bulk**, product groups have
  their **Expiration strategy**, and barcodes have **Auto print label** as real fields, like Brand, Leftover and
  Do Not Buy since 0.2. The Basil apps stop creating custom fields for them.
- Migration 9009 copies your current values over from those custom fields, which stay as they were. Import from
  Grocy fills the new fields the same way.
- **Bulk panels need no field name any more.** The Devices card's "Custom field that marks a bulk item" is gone: a
  paired Bulk panel shows the products marked Bulk.

## 0.4.4

- **Import from Grocy works again.** Its wizard showed an empty page after Start an import, since 0.2.2 grouped
  the admin page's cards.

## 0.4.3

- **Only admins can sign in to this admin page.** A user who isn't an admin gets a message instead, and is signed
  out again. They still sign in to Basil Web and the apps as before.

## 0.4.2

- **AI moved under Access.** Each user's AI switch is now in their **Access** panel on the Users card, next to
  Admin and Scan only, and it shows even when the server has no Gemini key of its own. Users with AI on have a
  sparkles mark beside their name.

## 0.4.1

- **Scan only, per user.** The Users card's **Access** has a Scan only switch: Basil Web and the Android app
  show that user Scan and nothing else, and it can't be switched off on the device. Pair it with Edit on Stock and
  None elsewhere for a scanner account.
- **"May use the Gemini key" now means Gemini at all.** With it off, Basil's apps turn AI off for that user, a
  Gemini key of their own included.
- Migration 9008 adds the Scan only setting, off for everyone. Import from Grocy keeps it for users who are
  already here.

## 0.4.0

- **Per-user access for each module.** On the **Users** card, **Access** opens a user's grid: None, View, Edit or
  Manage for Stock, the shopping list, recipes, the meal plan, chores, tasks, batteries, equipment and the calendar,
  and for each custom entity on its own. None hides it, View can't change it, Edit is day-to-day use, and Manage
  also sets it up: products and locations, the shopping lists, chore definitions, a custom entity's fields. The
  apps follow it as they update.
- **Admins** are set with a checkbox on the same grid. You can't take away your own admin, and there is always at
  least one.
- **New users are no longer admins.** They start with Edit everywhere. (grocy made every new user an admin.)
- A refused action says what's missing, such as "You don't have access to change Stock".
- Migration 9006 gives existing users the levels closest to their grocy permissions: Edit where they could act in
  a module, Manage where they could also edit master data, View elsewhere. Admins stay admins. Import from Grocy
  does the same.

## 0.3.1

- **Basil Bulk panels pair with the server**, like Capture devices. Tap **Add a device** on the admin page, then type
  the address and code on the panel's screen. Each panel gets its own key and its own settings: which product
  custom field marks a bulk item, and which shopping list its cart button adds to. A panel never gets the MQTT
  broker's password. A device now says what kind it is when it pairs, so one code works for a Capture or a Bulk.
- **The Devices card** (was Capture devices) shows a Bulk panel's item count, when it last synced and its last
  error. The pairing code box also shows the address to type.
- Migration 9007 lets a device be a Bulk with no MQTT topic prefix. Existing devices carry over unchanged, and
  so do devices kept through an import from grocy.

## 0.3.0

- **Act as.** An admin can use Basil as another user, with that user's access, until they stop: Basil Web 0.5.12
  offers it under More and Settings. The server takes the user from a `BASIL-ACT-AS` header on an admin's
  requests, so what's done goes in that user's name; `/api/admin/me` says who is acting (`acting_by`). Listed as
  `act_as` in `/api/system/info`.
- **A chore done early counts.** A daily, weekly, monthly or yearly chore done before it's due now counts as that
  one, and its next due date moves on: a Monday chore done on Saturday is next due the Monday after. Before, as in
  grocy, the next date came from when it was last done, so doing it early changed nothing you could see. Done late,
  it still runs from when it was done. Chores imported from grocy work the same way.
- **The admin page drops "Local address"**, which only repeated the address in the browser. The QR codes still
  use the server's network address when the page is opened on the server itself.
- **The admin page's footer** carries the credit line, as in the Android app.

## 0.2.2

- **The admin page groups its cards.** API Keys, Gemini and Users come first; then Label printer, MQTT broker
  and Capture devices; then Database and Import from Grocy; then Unknown barcodes. A wider gap sets each group
  apart.

## 0.2.1

- **The admin page's Gemini and Label printer headings say what's set.** Folded, Gemini reads "Key …NW4w in
  use" (the end of the key) and Label printer shows the printer's address, instead of "Key set" and "Set up".

## 0.2.0

- **Basil Capture devices pair with the server.** The admin page has a **Capture devices** card: **Add a
  Capture** shows a QR code and an 8-character code, good once for 10 minutes. A Capture scans it with its own
  barcode scanner (or its owner types the code on its web page) and gets its own API key, its settings and the
  MQTT broker. Each device's settings (which user it acts as, its MQTT topic prefix, the amount per scan, the
  shopping list, timings) are changed on the card, and it picks changes up within a minute. The card shows
  whether each device is online, its version, its last scan and any scans waiting. **Remove** revokes its key at
  once. The first Capture keeps today's `basil/capture` topics; later ones get `basil/<name>`. Capture's side of
  pairing comes in a Capture update.
- **An MQTT broker card.** The broker stays your own (Home Assistant's Mosquitto add-on, or any other): give its
  address and a user for Basil once, here, and paired devices get them from the server. The password is never
  shown again. **Test connection** logs in to the broker and says what went wrong, if anything.
- **Paired devices survive an Import from Grocy,** like Basil Server's own API keys.
- **The admin page and the database viewer have the README's header:** Basil, the leaf, then the page's name.
- For app developers: the device routes are `/api/basil/devices/...`, listed as `device_pairing` in
  `server.features`. The new table is `basil_devices` (migration 9004).

## 0.1.17

- **The add-on's API key option and `BASIL_API_KEY` are gone.** Basil Server creates a key on its first start
  and shows it on the admin page, where keys are made and revoked. A key either of them added before stays,
  and keeps working, until it's revoked there.
- **The admin page's Local address is right behind a proxy.** Opened at an address like
  `https://basil.example.com`, it showed that name with `:9283` added, which doesn't work. Opened directly, it
  now shows the address the page came from; opened from Home Assistant's sidebar on a public name, it shows the
  public address, or says it can't tell.

## 0.1.16

- **A database viewer for admins.** **Browse tables** on the admin page's Database card opens `/database` in a
  tab of its own: every table and view, 50 rows at a time, sorted by any column, with a search across every
  column and grocy's filters (`name~milk amount>2`), plus a box for read-only SQL (the first 1,000 rows, 5
  seconds at most). Handy for checking an Import from Grocy. It only reads: the server opens the database
  read-only for it, and password hashes, API keys and session tokens read as empty everywhere, SQL included.
  The routes are `/api/admin/db/...`, for admins only.

## 0.1.15

- **Labels print through Basil Server**, to the brother_ql label service (brotherql_grocylabels) or any grocy
  label printer webhook. Set its address on the new **Label printer** card, which has a **Print a test label**
  button, or with grocy's `LABEL_PRINTER_WEBHOOK` and `FEATURE_FLAG_LABEL_PRINTER` settings. A printer saved on
  the admin page turns on grocy's label printer feature flag, so the Basil apps show their print buttons.
  Under Home Assistant the card offers the Brother QL add-on's address
  (`http://98a9a3ce-brotherql-grocylabels:8000/print`) in one click; 2D grocycodes and JSON are already the
  defaults, as in grocy.
- **The apps hear why a label didn't print**: "No label printer is set up" (400), or that the printer couldn't
  be reached, didn't answer in 20 seconds, or answered with an error (502). Before, a failed print looked like a
  printed one.
- **Automatic labels print in the background**: labels on purchase ("Label per unit", "Single label") and the
  reprint when opening or moving changes the due date. A purchase no longer waits for the printer, or fails
  when it's off.
- **Chore labels**: `/api/chores/{id}/printlabel` works (it answered 501).

## 0.1.14

- **Fixes 0.1.13 not starting on some databases.** Its update stopped with "Unsupported product nesting level
  detected" when a product was nested two levels deep (grocy only checks nesting when a product is saved, so
  older data can have it), and the server then didn't start. The update now runs on such data, and touches only
  the products that have a brand, Leftover or Do Not Buy to copy. Nothing had changed in the database: the
  failed update was undone.

## 0.1.13

- **Products have a Brand, and Leftover and Do Not Buy are part of the product.** grocy has no brand, and the
  Basil apps kept Leftover and Do Not Buy in custom fields. Now they're columns of their own (`brand`,
  `leftover` and `do_not_buy` on products), and the values already in those custom fields are copied over when
  the server updates. The custom fields stay, untouched. Barcode lookups fill in the brand. `/api/system/info`
  lists `product_brand` and `product_flags`, and Basil for Android 3.3 and Basil Web 0.5.10 use them.
- **Import from Grocy fills them too**, from grocy's custom fields: a text field named or captioned Brand, and
  checkboxes named or captioned Leftover and Do Not Buy.

## 0.1.12

- **Looking up unknown barcodes is a server setting.** When a Basil app scans a barcode this server doesn't
  know, the server asks Open Food Facts, Open Products Facts and UPCitemdb for its name, brand and picture, and
  the app adds the product from that. Turn it off on the new **Unknown barcodes** card, and unknown barcodes are
  added by hand. It's on by default. Basil for Android 3.3 and Basil Web 0.5.9 use it in place of their own
  setting.

## 0.1.11

- **Gemini for every Basil app.** Save a Gemini API key on the new **Gemini** card, and Basil for Android and
  Basil Web use it for their AI features (new products, shelf life, prices, meal ideas) without a key of their
  own. The key stays on this server: apps reach Gemini through it, and the page only shows the key's last four
  characters. `BASIL_GEMINI_API_KEY` works too, for Docker.
- **Users:** a **May use the Gemini key** checkbox for each user. Everyone may until you untick it. Import from
  Grocy keeps the setting for users who already exist here.

## 0.1.10

- **Collapsible cards.** API Keys, Users, Database, Import from Grocy and Account fold up under their titles,
  with a short summary in the header (how many keys and users, the database's size, who you're signed in as).
  Connect Basil stays open. Each browser remembers which cards you opened.
- Account opens by itself while the default password is still in use, and Import from Grocy opens while an
  import is running.

## 0.1.9

- **Change password** under Account: your current password sits next to the **Change password** button, with the
  two new-password fields side by side below.
- Password fields show an eye instead of a Show chip: winking while the password is hidden, open while it shows.
- **Connect Basil:** the public address moved to the bottom of the card, below the addresses and version.
- **Users:** a line now separates the list from the **New user** button.

## 0.1.8

- **Database card** for admins: the database's size, pictures and files by kind, backups, free disk space, the
  schema's grocy migration and SQLite version, and the row count of each main table. It's also at
  `/api/admin/database`.
- **Users:** a white **New user** button opens the form; the fields stay hidden until then. Your own row has no
  **Set password**: change your own password under Account.
- **Passwords are typed twice** into password fields, each with a Show button, when adding a user, setting a
  user's password or changing your own. Set password no longer uses the browser's prompt box.

## 0.1.7

- **Import from Grocy is now a step-by-step wizard.** Press **Start an import**, then give grocy's address (filled
  in for you under Home Assistant) and an API key, and review what will be copied before anything changes. The
  rest of the admin page is hidden until you finish or cancel.
- A checkbox on the review step replaces the browser's confirm dialog: tick **Replace basil-server's data with
  grocy's** to enable **Import**.
- You can close the page while an import runs: it carries on, and the page picks it up again when you come back.

## 0.1.6

- `/objects/userobjects` includes each row's custom-entity values in `userfields` (every field of its entity, null
  where unset), so a client can load a whole custom entity in one request.

## 0.1.5

- **Chores.** `/chores` shows what's due and whose turn it is. Track, skip and undo executions, and recalculate
  assignments. Chores are now turned on for clients. Still to come: chore labels and merging chores.

## 0.1.4

- Switch from Grocy is now called **Import from Grocy**.
- The import's tests cover custom entities: their rows, field values and pictures.

## 0.1.3

- The import's result is readable: labels and notes in the green and red boxes were light grey and hard to see.
- The import's preview no longer shows a stray "null" when grocy has no warnings.

## 0.1.2

- **Switch from Grocy** on the admin page: enter a grocy server's address and an admin API key, check what it
  holds, then copy everything over grocy's API, including custom field values, pictures, files and users.
  basil-server's data is saved to `data/backups/` first, its API keys keep working, and passwords carry over
  for users with the same name.

## 0.1.1

- **Public address.** Admins can set the address Basil reaches this server from (such as a Cloudflare hostname).
  QR codes use it, and each QR code can switch to the local address instead.

## 0.1.0

- First release: a grocy-compatible API server for Basil, with an admin page to get the initial API key, create
  and revoke keys with QR codes the Basil app scans, and manage users. Runs on its own, in Docker or as a Home
  Assistant app, with optional HTTPS.
