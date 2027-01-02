<h1>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/header-dark.svg">
    <img src="docs/header.svg" alt="Basil Server" height="64">
  </picture>
</h1>

### *The back end for Basil's apps: grocy's API on grocy's database, and the way off grocy.*

Part of [Basil](https://github.com/sabourinj/Basil): [Android](https://github.com/sabourinj/basil-android) · [Web](https://github.com/sabourinj/basil-web) · **Server** · [Capture](https://github.com/sabourinj/basil-capture) · [Bulk](https://github.com/sabourinj/basil-bulk)

A back end that speaks [grocy](https://grocy.info)'s REST API, plus a few routes of its own. Apart from a small admin
page, it has no web UI: it sits behind [Basil Web](https://github.com/sabourinj/basil-web),
[Basil for Android](https://github.com/sabourinj/basil-android), Basil Capture and Basil Bulk, which all talk grocy's
API, so they work against it unchanged. It starts from grocy and is becoming Basil's own server; *Import from Grocy*
stays the way over for grocy users.

* **Same database.** The schema comes from grocy's own migrations, so an existing `grocy.db` opens as-is and
  a new one is built the same way grocy builds it. You can move between grocy and this server in either direction.
* **Same API.** Routes, query filters (`query[]=`, `order=`, `limit=`, `offset=`), JSON shapes, error format
  (`{"error_message": ...}`), the `GROCY-API-KEY` header and permissions all follow grocy. Stock logic (FIFO/FEFO
  consume, open, transfer, freezing, tare weight, compaction, undo) is ported from grocy's `StockService`.
* **HTTPS** from Let's Encrypt (or any) certificate files, with renewals picked up while running.
* **An admin page, not grocy's UI.** Open the server's address in a browser to get the initial API key, create
  and revoke keys, manage users and change passwords. Every key has a QR code that the Basil app scans to connect. There are also command-line tools and a key option for
  Home Assistant.

Python 3.11+, FastAPI, SQLite.

## Run it

With [uv](https://docs.astral.sh/uv/), from the `server` folder (it sets up Python 3.12 and the dependencies on
first run):

```bash
cd server
uv run basil-server --data ../data serve --port 9283
uv run pytest
```

On the first start it creates `data/grocy.db`, the default `admin` user (password `admin`), and an API key.
Open `http://<host>:9283` in a browser and sign in as `admin` to see that key and create more. The page asks you to
change the default password. The key is also printed at startup and saved to `data/initial-api-key.txt`.
Point Basil Web at `http://<host>:9283` with a key.

To bring over an existing grocy install's data, use **Import from Grocy** on the admin page (see below). Or
stop grocy and copy its `data/grocy.db` and `data/storage/` into the data folder first; any pending migrations run
on start.

### Docker

```bash
docker build -t basil-server server/
docker run -d --name basil-server --restart unless-stopped -p 9283:9283 -v "$PWD/data:/data" basil-server
```

Then open `http://<host>:9283` for the admin page.

### Home Assistant add-on

Add this repository in **Settings › Apps › App store › ⋮ › Repositories** (called Add-ons in older Home
Assistant versions), install **Basil Server**, and start it. **Basil Server** appears in the sidebar: it opens the
admin page through Home Assistant's ingress, already signed in as the first user, so there's no password to enter.
Copy a key there. In Basil's app options, set the Grocy URL to the address the page shows under "From another app"
(`http://<hostname>:9283`) and the Grocy API key to the key you copied.

To bring your data over from the grocy app, use **Import from Grocy** on the admin page with the address
`http://a0d7b954-grocy` and an API key from grocy.

## Import from Grocy

**Import from Grocy**, a button in the admin page's Database card, copies everything from a running grocy server,
over grocy's API. It opens a short wizard that hides the rest of the page until you finish or cancel:

1. **Where is grocy?** grocy's address as basil-server reaches it. Under Home Assistant it's filled in with
   `http://a0d7b954-grocy`.
2. **An API key from grocy.** It has to belong to a grocy admin. **Check** connects to grocy; nothing changes yet.
3. **Check what will be imported.** grocy's version, how much it holds, and what the import does. Tick
   **Replace basil-server's data with grocy's** to enable **Import**.

Then a progress bar runs to the result. You can close the page meanwhile: the import carries on, and the page
picks it up again when you come back. The import copies:

* every table: products, barcodes, units and conversions, locations, stock and its history, shopping lists,
  recipes, the meal plan, chores, custom fields and custom entities. grocy's ids are kept, so everything
  still points at the right thing.
* equipment and batteries, which Basil doesn't have, as custom entities: Equipment (name, description, manual)
  and Batteries (name, description, used in, charge interval, last charged, charges), with grocy's custom fields
  on them. A battery with a charge interval also gets a chore "Charge <name>". Migration 9014 converts an
  existing database's the same way.
* not grocy's tasks and task categories: Basil has no Tasks, and Chores do their job. The check before the import
  and its notes after say how many tasks were left behind. Migration 9019 removed an existing database's.
* custom field values, pictures and files (product and recipe pictures, equipment manuals, user pictures, file
  fields).
* users and their permissions, and the settings of the user whose key you used.

It builds a complete new database beside the live one, so a problem on the way leaves basil-server as it was.
Only when the copy is complete are the old database and files moved to `data/backups/before-grocy-import-<time>/`
and the new ones put in place. To go back, **Restore** that backup from the Database card's list of saved backups
(see [Backups](#backups)).

What grocy's API doesn't reveal, and what happens instead:

* **API keys.** grocy never lists them, so basil-server keeps its own. Apps already connected to basil-server stay
  connected; apps that used a grocy key need a key from the admin page.
* **Passwords.** A user with the same name in both keeps their basil-server password. Others need one set under
  Users before they can sign in. The admin running the import always stays signed in and an admin.
* **Other users' settings.** grocy only shows the settings of the user whose key is used.

## Backups

The admin page's **Database** card backs up and restores everything (admins only):

* **Export** downloads a backup now: one zip with `grocy.db`, taken with SQLite's backup API while the server keeps
  running, and the `storage` folder's pictures and files (product and recipe pictures, custom field files). The
  server's own settings, `basil-settings.json`, aren't in it: they hold keys and passwords for other services. The
  database does hold API keys and password hashes, so keep backups as private as the server.
* **Restore from a file** replaces everything with a backup: an exported zip, or a bare `grocy.db` from Basil or
  from grocy (then the pictures already here are kept). It's checked first (an SQLite database with grocy's tables,
  that passes its integrity check, and not from a newer server than this one), brought up to date with the
  migrations, and only then put in place. What was here is saved as `backups/before-restore-<time>/` first, which
  the card lists, so a restore can be undone with another. Nothing restarts: the next request reads the restored
  data, and the admin who restored stays signed in when the backup has a user of the same name.
* **Automatic backups** run every day or every week at a time you choose, and save `basil-backup-<time>.zip` in the
  data folder's `backups/`, keeping the last N (7 unless you say). **Back up now** makes one at once. The card shows
  how the last one went and when the next is due, and lists the saved backups to download, restore or delete.
* **Also copy to** sends each automatic backup off the machine, keeping the last N there too:
  * **Google Drive.** Google only lets an app into a Drive through an OAuth client registered to someone, so you
    bring your own (free). In the [Google Cloud console](https://console.cloud.google.com/), make a project and turn
    on the Google Drive API; under Google Auth Platform set it up as External, then under Audience **Publish app**
    (left in Testing, Google ends the connection after 7 days; Basil asks only for `drive.file`, to see the files it
    makes, so Google doesn't need to review it); under Clients, create a client of type **TVs and Limited Input
    devices**. Paste its client ID and secret on the card, Save, then **Connect Google Drive**: enter the code it
    shows at google.com/device from any phone or computer. This kind of sign-in needs no address for Google to come
    back to, so it works on a home server, in Docker or as the Home Assistant add-on. Backups go in a **Basil
    backups** folder in the Drive, and old ones go to its trash.
  * **WebDAV**, for Nextcloud, ownCloud, a NAS (Synology, QNAP), Koofr and other WebDAV servers: the folder's
    address, a username and a password (an app password, best). The folder is made if it isn't there.

  The client secret, refresh token and WebDAV password stay in `basil-settings.json` and are never sent back to the
  page.

As the Home Assistant add-on, the data folder is also in Home Assistant's own backups, which Home Assistant can
send to Google Drive itself (Settings, System, Backups). Basil's own backups add a copy you can restore from the
admin page without restoring all of Home Assistant.

## HTTPS with Let's Encrypt

Without HTTPS, API keys and passwords cross your network in plain text. basil-server serves HTTPS itself from a
certificate's files, on port **9443**, next to plain HTTP on 9283. HTTP stays on because Home Assistant's ingress and
other apps on the same machine use it. Let's Encrypt renews certificates in place every couple of months, and
basil-server checks the files every hour and switches to a renewed certificate without a restart.

Let's Encrypt only issues certificates for a **domain name you control**, such as `basil.example.org`. It can't issue
one for `192.168.1.35` or a `.local` name. It has two ways to check that the name is yours:

* **DNS challenge (best for a server only reachable at home).** Your DNS provider's API proves you own the
  domain, so nothing has to be open to the internet. certbot has plugins for Cloudflare, DuckDNS, Route 53 and
  others. Then make the name point at the server's LAN address: either a DNS record `basil.example.org → 192.168.1.35`,
  or a local override in your router or Pi-hole.
* **HTTP challenge.** Port 80 on the name has to be reachable from the internet while the certificate is issued
  and renewed.

Once it's on, open `https://<your-domain>:9443`. The admin page's local address and QR codes switch to that
address. The Basil app and Basil Web need the name, not the IP, or the certificate won't match.

### Home Assistant

1. Install Home Assistant's **Let's Encrypt** app (or **DuckDNS**, which gets a certificate for a free
   `*.duckdns.org` name). It writes `fullchain.pem` and `privkey.pem` to `/ssl`. If Home Assistant already has a
   certificate there for its own HTTPS, basil-server can use the same one.
2. In **Basil Server**'s options, turn on `ssl`. Change `certfile` and `keyfile` only if your files are named
   differently. Then restart the app.
3. Use `https://<your-domain>:9443`. Basil Web, as another app on the same Home Assistant, can keep using the
   internal `http://<hostname>:9283` address the admin page shows.

### Docker

Get the certificate with certbot. This example uses the DNS challenge with Cloudflare; put an API token with
Zone:DNS:Edit permission in `cloudflare.ini` as `dns_cloudflare_api_token = ...`:

```bash
docker run --rm -v "$PWD/letsencrypt:/etc/letsencrypt" -v "$PWD/cloudflare.ini:/cloudflare.ini:ro" \
  certbot/dns-cloudflare certonly --dns-cloudflare --dns-cloudflare-credentials /cloudflare.ini \
  -d basil.example.org --agree-tos -m you@example.org
```

Then mount the whole `letsencrypt` folder (the files in `live/` are links into `archive/`) and point basil-server
at them:

```bash
docker run -d --name basil-server --restart unless-stopped -p 9443:9443 -v "$PWD/data:/data" \
  -v "$PWD/letsencrypt:/etc/letsencrypt:ro" \
  -e BASIL_SSL_CERTFILE=/etc/letsencrypt/live/basil.example.org/fullchain.pem \
  -e BASIL_SSL_KEYFILE=/etc/letsencrypt/live/basil.example.org/privkey.pem \
  basil-server
```

Leaving out `-p 9283:9283` keeps plain HTTP inside the container. To renew, run the same certbot image with `renew`
from a cron job, for example daily. basil-server picks up the new files within the hour.

### Running it directly (macOS, Linux)

Install certbot (`brew install certbot`, or your distribution's package) and keep its files in a folder you own, so
basil-server can read the private key without root:

```bash
certbot certonly --manual --preferred-challenges dns -d basil.example.org \
  --config-dir ~/letsencrypt --work-dir ~/letsencrypt/work --logs-dir ~/letsencrypt/logs
.venv/bin/basil-server --data ./data serve \
  --ssl-certfile ~/letsencrypt/live/basil.example.org/fullchain.pem \
  --ssl-keyfile ~/letsencrypt/live/basil.example.org/privkey.pem
```

`--manual` has you add a DNS TXT record by hand, and has to be repeated for each renewal. A DNS plugin for your
provider, such as `certbot-dns-cloudflare`, makes `certbot renew` work unattended.

### Or a reverse proxy

A proxy such as Caddy or Nginx Proxy Manager can get and renew the certificate itself and forward to
`http://<server>:9283`. That needs no settings in basil-server. Enter the proxy's `https://` address as the admin
page's **Public address** so the QR codes use it.

**Cloudflare** works the same way:

* **Cloudflare Tunnel** (`cloudflared`, or Home Assistant's Cloudflared app): point the public hostname's service
  at `http://<server>:9283`. Cloudflare provides the HTTPS, so basil-server needs no certificate. If `cloudflared`
  runs on the same machine as basil-server, the log shows real client addresses.
* **Proxied DNS** (the orange cloud) to a port you forward: use SSL mode **Full (strict)** with a free Cloudflare
  **Origin Certificate**. Save its certificate and key as two files and pass them as `--ssl-certfile` and
  `--ssl-keyfile`, as with Let's Encrypt, then forward to port 9443. Origin certificates last up to 15 years, so
  there is nothing to renew.

Either way, the admin page is then reachable from the internet, not only from home. Give every user a strong
password, or put a Cloudflare Access policy in front of `/`. Don't put one in front of `/api/`: the Basil app signs
in with its API key and can't get past Access's login page.

## API keys

The admin page at `/` covers keys and users. Admins see and manage every user's keys; other users see their own.
Admins add users with **New user** and set other users' passwords with **Set password**. You change your own
password under Account, with your current one. Every new password is typed twice, into password fields with a
Show button. Admins also see a **Database** card: the database's size, pictures and files by kind, free disk
space, the schema's grocy migration, the row count of each main table, and [backups](#backups). Its **Browse tables** link opens
the database viewer at `/database` in a tab of its own: every table and view, a page at a time, sorted by any
column and filtered with a search or grocy's filters (`name~milk amount>2`), plus a box for read-only SQL. It
only reads: the database is opened read-only for it, and password hashes, API keys and session tokens always
read as empty, in tables, views and SQL alike. Admins only.

The same things from the command line:

```bash
basil-server keys list
basil-server keys create --user admin --description "Basil Web"
basil-server keys revoke 3
basil-server users create basil          # asks for a password
basil-server users password admin        # asks for a new password
```

Over HTTP, the routes the admin page uses. They accept an API key, or the session token from `login` in a
`BASIL-SESSION` header:

| Method | Path | |
|---|---|---|
| `POST` | `/api/admin/login` | `{"username", "password"}` → `{"token", "user"}`. Sessions last 10 days and are kept in grocy's `sessions` table |
| `POST` | `/api/admin/logout` | End the session in `BASIL-SESSION` |
| `GET` | `/api/admin/me` | Who's signed in, how, whether they're an admin, and whether they still have the default password |
| `POST` | `/api/admin/password` | `{"current_password", "new_password"}`: change your own password (8+ characters) and sign out your other sessions |
| `GET` | `/api/admin/api-keys` | Your keys (all keys for an `ADMIN`), without the secret |
| `GET` | `/api/admin/api-keys/{id}/key` | One key's secret (your own, or any key for an `ADMIN`) |
| `GET` | `/api/admin/api-keys/{id}/qr?url=http://host:9283` | The key as a QR code (SVG) in grocy's format, `<url>/api\|<key>`, which the Basil app scans to connect. Without `url`, the public address |
| `POST` | `/api/admin/grocy-import/check` | `{"url", "api_key"}`: what Import from Grocy would copy (`ADMIN` only) |
| `POST` | `/api/admin/grocy-import` | `{"url", "api_key"}`: replace everything with grocy's data, in the background (`ADMIN` only) |
| `GET` | `/api/admin/grocy-import` | How the import is going: `state` (`running`, `done`, `failed`), `step`, `done` of `total`, `notes`, `summary` |
| `GET` | `/api/admin/database` | `database` (size, unused space, last change, journal mode, SQLite version, migrations), `storage` (size and files per group), `tables` (row counts), `backups`, `disk` (free and total) (`ADMIN` only) |
| `GET` | `/api/admin/backups` | `settings` (`schedule`: `off`, `daily` or `weekly`; `at`; `keep`), `next_run`, `status` (how the last backup went: `at`, `ok`, `message`, `file`, `size`, `cloud`), `cloud` (the target, without its secrets) and `saved` (the backups in `data/backups`) (`ADMIN` only) |
| `PUT` | `/api/admin/backups` | `{"schedule": "daily", "at": "03:00", "keep": 7, "cloud": {"type": "gdrive", "client_id", "client_secret"}}` or `"cloud": {"type": "webdav", "url", "username", "password"}`, or `{"type": "none"}` to stop copying. Any can be left out; a left-out secret keeps the saved one (`ADMIN` only) |
| `POST` | `/api/admin/backups/run` | Back up now, here and to the cloud target → how it went (`ADMIN` only) |
| `POST` | `/api/admin/backups/test` | Check the cloud target can be reached (`ADMIN` only) |
| `POST` | `/api/admin/backups/gdrive/connect` | Start Google's sign-in: `user_code` to enter at `verification_url`, and the `interval` to poll at (`ADMIN` only) |
| `POST` | `/api/admin/backups/gdrive/poll` | `state`: `pending`, `connected` (with `account`), `denied` or `expired` (`ADMIN` only) |
| `GET` | `/api/admin/backups/export` | A backup of everything now, as a zip (`ADMIN` only) |
| `POST` | `/api/admin/backups/restore` | A backup's zip, or a `grocy.db`, as the body (`application/octet-stream`): replace everything with it → `before_restore`, `files_restored`, `migrations_applied`, `counts`, `notes` (`ADMIN` only) |
| `GET` | `/api/admin/backups/saved/{name}` | Download a saved backup; a folder comes zipped (`ADMIN` only) |
| `POST` | `/api/admin/backups/saved/{name}/restore` | Replace everything with a saved backup (`ADMIN` only) |
| `DELETE` | `/api/admin/backups/saved/{name}` | Delete a saved backup (`ADMIN` only) |
| `GET` | `/api/admin/db/tables` | The database viewer's tables and views: `name`, `type` (`table` or `view`), `columns` (`name`, `type`, `pk`, `hidden` for the secret ones) and `rows` for tables (`ADMIN` only) |
| `GET` | `/api/admin/db/tables/{name}?limit=50&offset=0&order=name:asc&search=milk&query[]=amount>2` | One page of a table or view: `columns`, `rows` (arrays, in column order; a blob as `{"blob": size, "hex": "..."}`), `total` matching, `limit`, `offset`. `search` looks in every column; `query[]` takes grocy's filters. Up to 500 rows a page (`ADMIN` only) |
| `POST` | `/api/admin/db/sql` | `{"sql": "SELECT ..."}` → `columns`, `rows`, `truncated`: one read-only statement (`SELECT`, `WITH`, informational `PRAGMA`s), the first 1,000 rows, 5 seconds at most (`ADMIN` only) |
| `PUT` | `/api/admin/settings` | `{"public_url": "https://basil.example.org", "gemini_api_key": "...", "tmdb_api_key": "...", "barcode_providers": [{"id": "openfoodfacts", "on": true}, ...], "label_printer_webhook": "http://192.168.1.10:8000/print"}`: the public address QR codes use, the Gemini key Basil's apps share, the TMDB key the movies lookup uses, which catalogs unknown barcodes are looked up in and in what order (`"barcode_lookup": true` or `false` still turns them all on or off), and where labels are printed (`ADMIN` only; any can be left out, and `""` clears the text ones). Kept in `data/basil-settings.json` |
| `POST` | `/api/admin/label-printer/test` | Prints a test label through the label printer webhook, with the same errors as the apps get (`ADMIN` only) |
| `GET` | `/api/admin/gemini` | `configured`, `hint` (the key's last 4 characters, never the key), `source` (`settings` or `environment`) and `allowed_user_ids` (`ADMIN` only) |
| `PUT` | `/api/admin/users/{id}/ai` | `{"allowed": false}`: whether that user may use the Gemini key. Everyone may until an admin says otherwise (`ADMIN` only) |
| `POST` | `/api/admin/api-keys` | `{"description": "...", "user_id": 2, "expires": "2027-01-01 00:00:00"}` → the new key. Only an `ADMIN` can create keys for other users |
| `PUT` | `/api/admin/api-keys/{id}` | `{"description": "Kitchen tablet"}`: rename a key (your own, or any key for an `ADMIN`) → the key as listed |
| `DELETE` | `/api/admin/api-keys/{id}` | Revoke a key (your own, or any key for an `ADMIN`) |

These routes are this server's addition. grocy does all this in its own web UI.

### Gemini for Basil's apps

With a Gemini key saved on the admin page (or in `BASIL_GEMINI_API_KEY`), Basil's apps use Gemini without a key of
their own. They call `/api/basil/gemini/v1beta/...` in place of Google's
`https://generativelanguage.googleapis.com/v1beta/...`, with their usual `GROCY-API-KEY`, and the server passes the
request on with its key. Only listing models and `models/{model}:generateContent` are passed on. `/api/system/info`
lists `gemini` in `server.features` when there's a key and the caller's user may use it; apps offer the server's
Gemini only then, and a key saved in an app still comes first.

### Sharing products with Open Food Facts

An admin can set up one [Open Food Facts](https://world.openfoodfacts.org) account for the server on the admin page
(username, password and a contact email; or `BASIL_OFF_USER_ID`, `BASIL_OFF_PASSWORD` and `BASIL_OFF_CONTACT_EMAIL`).
`/api/system/info` then lists `off_contribute` in `server.features`, and Activity review offers **Share with Open
Food Facts** on products with a barcode. The person sending reads the name, brand and quantity off the package and
takes a front photo then (required; ingredients and nutrition photos are optional), as OFF's terms ask.

* `GET /api/basil/off/products/{id}`: what OFF has for the product's barcodes, what it lacks, and Basil's values for it
* `POST /api/basil/off/products/{id}`: `{"barcode", "product_name", "brands", "quantity", "photos": {"front", ...},
  "confirmed": true}`. It makes the product on OFF, or adds the fields and photos OFF lacks. It never overwrites
  what OFF has, and it refuses to send the same thing twice
* `POST /api/basil/off/products/{id}/decline`: "Not this one"

Each try goes in `basil_off_contributions`. The password never leaves the server. Every call to OFF, lookups
included, sends `User-Agent: Basil/<version> (<contact email>)`. A **Staging server** switch sends contributions to
`world.openfoodfacts.net` instead, to try it out.

### Looking up unknown barcodes

`GET /api/basil/barcode-lookup/{barcode}` asks the catalogs an admin turned on (Open Food Facts, Open Products
Facts and UPCitemdb, in that order unless they changed it) about a barcode (6 to 14 digits) and returns what the
first that knows it says: `source`, `name`, `brand`, `categories`,
`notes` (the package size, like `Package: 400 g`) and `image_url`. It's 404 when none knows it and 502 when none
could be reached. Only the barcode leaves the server. The app that asked then adds the product its own way.

Under **Unknown barcodes** on the admin page, an admin turns each catalog on or off and drags them into the order
they're asked (`barcode_providers` in `data/basil-settings.json`; before 0.6.1 it was one `barcode_lookup` switch,
read as every catalog on or every one off). `/api/system/info` lists `barcode_lookup` in `server.features` while
any catalog is on, and Basil's apps add unknown barcodes by hand when none is. grocy's own `/api/stock/barcodes/external-lookup` is
separate and unchanged.

### Printing labels

Labels print the way they did with grocy: the server POSTs each label to a webhook, normally
[brotherql_grocylabels](https://github.com/sabourinj/brotherql_grocylabels), which renders it and prints it on a
Brother QL. Set the webhook's address under **Label printer** on the admin page, or with grocy's settings
(`LABEL_PRINTER_WEBHOOK` and `FEATURE_FLAG_LABEL_PRINTER`, below). An address saved on the admin page wins, and
turns `FEATURE_FLAG_LABEL_PRINTER` on in `/api/system/config`, which is what makes Basil's apps show their print
buttons. **Print a test label** there checks the connection.

Under Home Assistant, with both as add-ons, the address is `http://98a9a3ce-brotherql-grocylabels:8000/print`
(the hostname on the label add-on's **Info** tab; `98a9a3ce` comes from its repository's URL, so it's the same
everywhere), and the card offers it with **Use the Brother QL add-on**. Or use Home Assistant's own address with
port 8000. The defaults already match that add-on, as they did grocy's: a 2D grocycode (`GROCYCODE_TYPE`), sent as
JSON (`LABEL_PRINTER_HOOK_JSON`).

The webhook gets what grocy sent: `product` (or `recipe`, `chore`), `grocycode`, `details`, and for a stock entry
`stock_entry` and `due_date` (`DD: 2026-12-31`), plus `LABEL_PRINTER_PARAMS`. It's JSON, or form fields like
`stock_entry[purchased_date]` with `LABEL_PRINTER_HOOK_JSON` off. brotherql_grocylabels reads either.

* **`GET .../printlabel`** (products, stock entries, recipes, chores) prints while the app waits and returns the
  label's data. It answers `400` when no printer is set up, and `502` when the printer can't be reached, takes
  more than 20 seconds, or answers with an error, with the reason in `error_message`. grocy reported these as a
  generic `400`, or not at all.
* **Automatic labels** (buying with "Label per unit" or "Single label", and the reprint when opening or moving
  changes the due date of a product with "Auto reprint stock entry label") print in the background, one at a
  time, only with `FEATURE_FLAG_LABEL_PRINTER` on. A purchase doesn't wait for the printer, and doesn't fail
  when it's off; the failure is logged. grocy printed these inside the purchase, which failed with the printer.
* With `LABEL_PRINTER_RUN_SERVER` off, the routes only return the data, for a client to send (grocy's
  browser-side printing). Basil's apps don't do that.

brotherql_grocylabels' optional Grocy lookup (`GROCY_URL`, `GROCY_API_KEY`), which puts the opened date on a
label reprinted on opening, works with this server's address and an API key from it.

### Product fields grocy doesn't have

Products have three columns grocy's don't: `brand` (text), and `leftover` and `do_not_buy` (0 or 1). They're read
and written with the rest of the product, through `/api/objects/products`. `/api/system/info` lists
`product_brand` and `product_flags` in `server.features`, and Basil's apps use them only then: on grocy they keep
Leftover and Do Not Buy in products custom fields, and have no brand.

The update that adds them (migration 9003) copies in what those custom fields already hold, and Import from Grocy
does the same with grocy's: a text field named or captioned Brand, and checkboxes named or captioned Leftover and
Do Not Buy. The custom fields themselves are kept as they were.

Meal plan entries have three more: `instructions` (text), `ai_generated` (0 or 1) and `picture_file_name` (a file in
the `userfiles` group, served at `/api/files/userfiles/<base64 name>`), through `/api/objects/meal_plan`.
`/api/system/info` lists `meal_fields`, and Basil's apps then plan a meal idea's steps, picture and AI mark in them
and make no meal plan custom fields; on grocy they keep using the Instructions, AI Generated and Picture custom
fields. Migration 9039 and Import from Grocy copy those fields' values in, the same way, and leave the fields be.

Under Home Assistant, requests that arrive through ingress (from the Supervisor's proxy at `172.30.32.2`, with an
`X-Ingress-Path` header, and only when `SUPERVISOR_TOKEN` is set) are let in as the Home Assistant user's
namesake in basil-server if there is one, or the first user.

## AI assistants (MCP)

`/mcp` offers the household to an AI assistant such as Claude, over the
[Model Context Protocol](https://modelcontextprotocol.io): ask it what's expiring, to use two eggs, to put a
recipe's missing ingredients on the list or plan dinner for Friday. It's the protocol's Streamable HTTP
transport, stateless and tools only.

It signs in with an API key, as the apps do: `Authorization: Bearer <key>` (or the `GROCY-API-KEY` header).
Make the assistant a key of its own, named for it ("Claude"), for the person it acts as. Everything it does is
theirs, with their module levels from the admin page's Users card: someone with View on Stock can ask what's in stock but not use
any. Activity shows its changes as that person's, connected through that key, and revoking the key cuts it off.
Outside your own network, use HTTPS: the key travels with every request.

**Claude Code**:

```bash
claude mcp add --transport http basil https://basil.example.org:9443/mcp --header "Authorization: Bearer <key>"
```

**Claude Desktop** reaches servers that take a key in a header through `mcp-remote`, in
`claude_desktop_config.json`:

```json
{"mcpServers": {"basil": {"command": "npx", "args": ["mcp-remote", "https://basil.example.org:9443/mcp",
  "--header", "Authorization: Bearer <key>"]}}}
```

Claude on the web and on phones adds servers as connectors, which sign in with OAuth rather than a key, so
they can't use `/mcp` yet.

The tools take names as people say them. Those that read take part of a name ("milk"); those that change
things want a whole name or an id, so "egg" never means Eggplant, and when a name fits several they're listed
with their ids to pick from. Amounts are in each product's stock unit.

| Tool | |
|---|---|
| `find_products` | Products by part of a name, brand or a barcode, with their stock and unit |
| `get_stock` | What's in stock, where, how much is opened and the soonest due date; one location or all |
| `get_expiring` | Due within some days, overdue, expired, and below minimum stock |
| `use_stock` | Take an amount out of stock, used or thrown out → a `transaction_id` |
| `add_stock` | Put an amount into stock, with a best-before date, location and price → a `transaction_id` |
| `undo_stock_change` | Take back a stock change by its `transaction_id` |
| `get_shopping_list` | Each list's items, with ids, amounts and whether they're checked off |
| `add_to_shopping_list` | A product, its amount added to any already there, or a note |
| `check_off_shopping_items` | Check items off, or back on, by id |
| `remove_from_shopping_list` | Take items off a list, by id |
| `get_meal_plan` | What's planned, by day and meal section, school meals included |
| `plan_meal` | A recipe, product or note on a day, in a meal section |
| `set_meal_done` | Mark a planned meal eaten, which settles requests for its recipe |
| `find_recipes` | Recipes by name, with whether each can be made from stock |
| `get_recipe` | A recipe's ingredients, whether each is in stock, and its steps |
| `add_missing_ingredients_to_shopping_list` | A recipe's missing ingredients on the shopping list |
| `get_chores` | When each chore is due, whose turn it is and when it was last done |
| `complete_chore` | Check a chore off now, or skip this turn |
| `get_recent_activity` | What's happened lately, as the apps' Activity shows it (needs Manage on a module) |

## Configuration

Settings use grocy's names. Set them as environment variables with grocy's `GROCY_` prefix (the same as grocy's
Docker images), or in `data/config.json` without the prefix:

```bash
GROCY_CURRENCY=EUR GROCY_DEFAULT_LOCALE=de basil-server serve
```

`/api/system/config` returns them, including the `FEATURE_FLAG_*` switches Basil reads.

| Variable | Default | |
|---|---|---|
| `BASIL_DATA_DIR` | `./data` | Holds `grocy.db` and `storage/` |
| `BASIL_SSL_CERTFILE`, `BASIL_SSL_KEYFILE` | | Certificate chain and private key for HTTPS (`--ssl-certfile`, `--ssl-keyfile`) |
| `BASIL_HTTPS_PORT` | `9443` | HTTPS port (`--https-port`) |
| `BASIL_CERT_CHECK_SECONDS` | `3600` | How often to look for a renewed certificate |
| `BASIL_PUBLIC_URL` | | Public address for QR codes, used when none is saved from the admin page |
| `BASIL_GEMINI_API_KEY` | | Gemini key for Basil's apps, used when none is saved from the admin page |
| `BASIL_TMDB_API_KEY` | | TMDB API key (or read access token) for the movies lookup, used when none is saved from the admin page |
| `BASIL_OFF_USER_ID`, `BASIL_OFF_PASSWORD` | | The Open Food Facts account for sharing products, used when none is saved from the admin page |
| `BASIL_OFF_CONTACT_EMAIL` | | The email in the User-Agent of every call to Open Food Facts |
| `BASIL_OFF_STAGING` | `false` | Share with OFF's staging server instead |
| `GROCY_DISABLE_AUTH` | `false` | Skip API keys and act as user 1. Only behind something that authenticates |
| `GROCY_STOCK_BARCODE_LOOKUP_PLUGIN` | `OpenFoodFactsBarcodeLookupPlugin` | For `/stock/barcodes/external-lookup` |
| `GROCY_FEATURE_FLAG_LABEL_PRINTER` | `false` | Basil's apps show print buttons, and purchases print automatic labels. On whenever the admin page sets a printer |
| `GROCY_LABEL_PRINTER_WEBHOOK` | | Where labels are POSTed, e.g. `http://192.168.1.10:8000/print`. An address saved on the admin page wins |
| `GROCY_LABEL_PRINTER_RUN_SERVER` | `true` | The server sends the labels. Off, the `printlabel` routes only return the data |
| `GROCY_LABEL_PRINTER_PARAMS` | `{"font_family": "Source Sans Pro (Regular)"}` | Added to every label (JSON) |
| `GROCY_LABEL_PRINTER_HOOK_JSON` | `true` | Send JSON; `false` sends form fields |

## What's covered

Implemented: `/system/*`, `/objects/{entity}` (all of grocy's exposed entities, with userfields), `/userfields`,
`/files`, `/users`, `/user`, `/user/settings`, all of `/stock/*` (including by-barcode and Grocycodes, bookings,
transactions and undo, merge and copy, external barcode lookup, print labels), all of `/stock/shoppinglist/*`,
`/recipes/*`, `/chores/*` (what's due and whose turn it is, tracking, skipping and undoing), and
`/openapi/specification`.

Not yet: calendar/iCal, thermal printing (`/print/shoppinglist/thermal`), and chores' `merge`. Those routes answer
`501`, and the calendar's feature flag (`FEATURE_FLAG_CALENDAR`) is off by default so clients hide it.

Not at all: equipment and batteries (`/batteries/*`, `/objects/equipment`, `/objects/batteries`). Custom entities and
chores do their job, and migration 9014 converted any there were. Nor tasks (`/tasks/*`, `/objects/tasks`,
`/objects/task_categories`): chores do their job, and migration 9019 removed any there were. `FEATURE_FLAG_EQUIPMENT`,
`FEATURE_FLAG_BATTERIES` and `FEATURE_FLAG_TASKS` are always false, so clients that know grocy hide them.

### Where it differs from grocy

* **Undoing a purchase** takes back only that purchase's amount. grocy deletes the whole stock entry, which,
  after it compacts same-day purchases into one entry, also removes the earlier purchases.
* **Undoing a weekly chore** moves its due date back. grocy's `chores_current` view counts undone executions
  when it works out a weekly chore's next day, so there the due date stays where the undone execution put it.
* **`/objects/userobjects` includes each row's custom-entity values** in `userfields` (every field of its
  entity, null where unset), so a client can load a whole custom entity in one request. grocy leaves them out,
  and clients ask `/userfields/userentity-<name>/<id>` for each row.
* **Requests that change data run in one transaction**, so a request that fails changes nothing.
* **Text isn't run through HTML Purifier.** grocy sanitizes request bodies for its own web UI. Clients that
  display the data should escape it (Basil does).
* **API keys** record `last_used` at most once a minute, and only an `ADMIN` can delete other users' keys
  through `/objects/api_keys`.
* **Deleting a user** also deletes their API keys and sessions, and you can't delete yourself.
* `/system/info` reports the grocy version whose API this follows, the Python version as `php_version`, and a
  `server` field naming basil-server.
* **Label printing** reports printer failures (`502`) and a missing printer (`400`), and prints automatic labels
  in the background (see [Printing labels](#printing-labels)).
* `/system/localization-strings` returns `{}`.

## Tests

```bash
cd server && uv run pytest
```

[uv](https://docs.astral.sh/uv/) builds the environment from `uv.lock` on first run, with the same command on
macOS, Windows and Linux.

## License

MIT. The schema, OpenAPI specification and ported logic come from grocy (MIT, © Bernd Bestel). See [LICENSE](LICENSE).

The admin page bundles Basil Web's fonts, Plus Jakarta Sans and JetBrains Mono, which are under the SIL Open Font
License 1.1 (see `server/basil_server/web/assets/fonts/`).
