# WoW Forever Auction House flip scanner

Scans the WoW Forever Auction House once an hour through Blizzard's Battle.net API and writes a ranked list of listings worth buying and reselling, sized for a small bankroll that should grow steadily.

It is set up for **US, Normal ruleset, Alliance** (house 111), at 20 minutes past each hour.

## What you get each hour

`reports/latest.html` opens in any browser and shows:

- **Vendor flips:** listings priced below what a vendor pays for the item, grouped per item and shown only when the total profit is at least 10 silver (`min_vendor_profit`). Buy them and sell to any vendor; there are no auction house fees, so these are risk-free. The Battle.net item API gets the vendor price wrong for some WoW Forever items, so only prices read in game count: the addon asks the game for each item's vendor price, redoes the row with it (or drops it), and the sync helper sends those prices back so later scans use them. Until an item has been checked in game, the report lists it under "not checked in game yet" instead of as a flip.
- **Market flips:** listings well below the item's usual price. For each one it lists which listings to buy (quantity at price), what to relist at for 24 hours, the expected profit after the 5% cut and deposits, and how many days it should take to sell.
- **Skipped deals:** cheap listings that failed a rule, with the reason, so you can see what the scanner is avoiding.

`reports/latest.csv` holds the same list, and `reports/flag_log.csv` keeps every flag ever raised so the rules can be tuned later.

**You get flips from the first scan, and they get safer as history builds:**

| History | What you get |
| --- | --- |
| From the first scan | **Vendor flips**, and **snapshot flips** (riskier): an item whose cheapest listings are at least 30% under the median of its other listings. There is no sales history yet, so these use a smaller bankroll share (10% per flip), a 30% ROI floor, need 8+ other listings and never buy more than a quarter of the supply. |
| From day 2 | **Early market flips**, marked "early": the normal rules, but stricter. At day 2 the discount and ROI floors are 15 points higher, the item must sell twice as often, and a flip may use only half the usual share of bankroll. These ease off day by day. |
| From day 7 | **Market flips** on the normal rules below. Snapshot flips continue only for items with under 2 days of history, such as ones newly listed. |

## Setup on Windows

### 1. Get Battle.net API credentials

1. Sign in at <https://develop.battle.net/access/clients> with your Battle.net account.
2. Click **Create Client**. Any name works; leave the redirect URL blank and tick "I do not have a service URL".
3. Keep the page open; you need the **Client ID** and **Client Secret** in step 3.

Treat the secret like a password: it only goes in the `.env` file on your PC, never in chat or in the repository.

### 2. Install Python and the scanner

Install Python 3.11 or newer from <https://www.python.org/downloads/> (tick "Add python.exe to PATH"). Then in PowerShell:

```powershell
git clone https://github.com/hagel05/WoWFAuctionWealthBuilder.git
cd WoWFAuctionWealthBuilder
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e .
```

The scanner uses only Python's standard library, so there is nothing else to install.

### 3. Add your credentials and settings

```powershell
copy .env.example .env
copy config.example.toml config.toml
notepad .env
```

Paste your Client ID and Secret after `BLIZZARD_CLIENT_ID=` and `BLIZZARD_CLIENT_SECRET=` and save. Both `.env` and `config.toml` are in `.gitignore`.

`config.toml` already holds the right realm and the default rules; edit `bankroll_gold` if you have more or less than 30g.

### 4. Check the API works

```powershell
wowflip check
```

This gets a token, lists the rulesets and auction houses, counts listings in house 111, and looks up one item to see whether the API returns its vendor price. If it fails, see [Troubleshooting](#troubleshooting).

### 5. Run a scan

```powershell
wowflip scan
start reports\latest.html
```

### 6. Run it every hour

Either register a scheduled task (runs even when no window is open, as long as you are logged in and the PC is awake):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_task.ps1
```

This creates a task called "WoW Flip Scanner" that runs `scripts\run_scan.bat` at :20 every hour. Output goes to `data\task.log`. Remove it with `Unregister-ScheduledTask -TaskName "WoW Flip Scanner"`.

Or keep a window open with `wowflip scan --loop --now`, which scans immediately and then at :20 every hour until you press Ctrl+C.

Missed hours are fine. They leave gaps in the history, and the scanner only counts sales across gaps short enough to tell a sale from an expired listing.

## In-game addon

The **WoWFlip** addon shows the flip list in game. When you open the Auction House, a **Flips** panel docks beside it:

- **Market** tab: each flip with what to buy (quantity and the most to pay per unit), what to relist at, and the profit after fees. Hover a row to see the exact listings to buy.
- **Snapshot** tab: the riskier flips judged from current listings only (tagged "risky"). Hover a row to see what the other listings ask. Early market flips show an "early" tag on the Market tab.
- **Vendor** tab: listings under what a vendor pays.
- **Click** a row to search for it in Blizzard's Auction House window. **Right-click** a row to cross it off until the next scan.
- A cost shown in red means you do not have that much gold on you.

### Buy, collect, list

Blizzard only allows a purchase or a posting from your own click, so each one is a button in a confirm window. Nothing is ever bought or posted without that click.

1. **Buy** (button on each row). The addon checks live prices and plans the purchase within the flip's limits: never above its max price per unit, never more units than the flip, never more than the per-flip share of your bankroll (15% while careful), and never more gold than you have.
   - Stackable goods (herbs, ore, cloth, potions): the window shows the quantity, price each and estimated total. **Get exact price** asks Blizzard for the final total, and **Buy for <total>** pays it. If the total came back above the flip's limit, the purchase is cancelled and nothing is spent.
   - Other items: one **Buy for <price>** click per listing, with the running total shown.
2. **Collect AH mail** (button under the mailbox window). Takes items and gold out of Auction House mail: purchases, sales, and expired or cancelled auctions. It skips cash-on-delivery and ordinary mail.
3. **List** (the panel's **Sell** tab shows the flips you bought that are now in your bags). The window shows price each, the total, the deposit, the 5% AH cut, what you receive, and your profit compared with what you paid. If someone is already listed lower, it matches their price (at the same price the newest listing sells first, so there is no need to undercut), but never goes below your break-even. **Length** switches between 24h, 2h and 8h, and the deposit updates with it (5%, 20% or 60% of the vendor price). The length you pick is remembered; `/flip length 2|8|24` sets it directly.

   Which length: the deposit is the same per hour (2.5% of the vendor price) and comes back when the item sells, and at the same price the newest listing sells first. So while you are playing, **2h** listings relisted as they expire keep you at the front of the queue for little risk. Before logging off, switch to **8h or 24h** so you stay listed while away.
- **Item tooltips** everywhere get a line such as "Flip: buy up to 12s each (8), relist at 18s", plus the item's market value and daily sales.

Commands: `/flip` shows or hides the panel, `/flip left` or `/flip right` docks it on that side, `/flip auto` turns opening with the AH on or off, `/flip tooltip` turns the tooltip lines on or off, `/flip length 2|8|24` sets the default auction length for List, `/flip status` says when the data was scanned, and `/flip scan` scans the whole Auction House (see below).

### Scan the Auction House from the game

The panel's **Scan** button (or `/flip scan`) reads every listing on the Auction House right now, the way Auctioneer and TradeSkillMaster do their full scan: one request (`C_AuctionHouse.ReplicateItems`) returns the whole house, and the addon reads it a thousand listings per frame so the game doesn't freeze. Blizzard allows **one full scan every 15 minutes** (shared with any other addon that does one), so the button counts down until the next one. Keep the AH window open while it reads; closing it stops the scan and nothing is saved.

When it finishes, right away in game:

- The market, snapshot and hold flips you already have are re-checked against live prices. Ones that sold out disappear; the rest show how many are still there at or under the flip's max price, and the cost and profit at those prices.
- The **Vendor** tab is rebuilt from the live listings.
- The status line says "live just now".

New market and snapshot flips need the scanner's full rules and price history, so they come one step later:

1. Type `/reload`. The game saves the scan (the last four are kept) in the addon's saved variables.
2. Within a few seconds the sync helper notices, sends the scan to the scanner (or, on the scanner PC, adds it directly), and the scanner stores it as a price snapshot tagged `addon` next to the hourly ones and rescores the flips from it.
3. `/reload` once more for the fresh list.

In-game scans only count from the Alliance Auction House (the one the scanner tracks); a scan from a Horde character is ignored. They add price points but never sales: the game doesn't give auction ids, so sales are still worked out between hourly scans only.

### How the data gets into the game

Addons cannot use the internet, so the data travels the way TradeSkillMaster's helper does it: after each scan, the scanner (or the sync helper on another PC) writes the list into a second small addon, **WoWFlipData**, in your AddOns folder. The game reads it when you log in or type `/reload`, so **type `/reload` after the :20 scan to see the new hour's list**. The panel turns red when its data is more than 90 minutes old.

The addon also notes your gold each time you open the Auction House. The game saves that when you log out or `/reload`, and the next scan uses it as your bankroll, so you no longer need `wowflip bankroll`.

### Setup on the PC where the scanner runs

1. Install the addon (default WoW folder shown; pass `-WowDir` if yours differs):

   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\install_addon.ps1
   ```

2. Add your WoW folder to `config.toml`:

   ```toml
   [addon]
   wow_dir = "C:/Program Files (x86)/World of Warcraft"
   ```

3. Run `wowflip scan` (or wait for the hourly task), then `/reload` in game. Check it with `/flip status`.

Nothing else is needed on this PC: every scan updates the addon directly. `wowflip sync` does the same thing on demand.

### Other PCs, and the TrueNAS setup

When the scanner runs on a server (see "Running in Docker" below), each PC you play on runs the small **sync helper**, which fetches the latest list from the server every 5 minutes and sends your in-game gold back. On the PC that used to run the scanner, `scripts\move_to_server.ps1` sets this up for you; the steps below are for other PCs.

1. Download **WoWFlipSync** from the latest successful run on the repository's Actions tab (or build it with `scripts\build_sync_exe.ps1`). It contains `WoWFlipSync.exe`, the addon and the install scripts. No Python needed.
2. Install the addon with `scripts\install_addon.ps1`.
3. Next to `WoWFlipSync.exe`, create `config.toml`:

   ```toml
   [addon]
   wow_dir = "C:/Program Files (x86)/World of Warcraft"
   sync_url = "http://truenas.local:30087"   # or https://wowflip.yourdomain.com
   ```

   If the server has `WOWFLIP_API_TOKEN` set, set the same value as a Windows environment variable on the PC.
4. Run `install_sync_task.ps1` from that folder so the helper starts at every logon. `WoWFlipSync.exe --once` syncs a single time.

If you play on more than one character, set `bankroll_characters = ["Name - Realm", ...]` under `[addon]` to add up their gold; otherwise the last character that opened the Auction House is used.

## Keeping your bankroll current

With the addon installed and `wow_dir` set, this is automatic (see above). Without it, per-flip limits are a share of your gold (15% while careful), so tell the scanner when your gold changes:

```powershell
wowflip bankroll 42.5     # set to 42g 50s
wowflip bankroll          # show the current value and profile
```

Above 200g it switches automatically from the **careful** profile (trade goods and consumables, 2 days to sell) to **balanced** (adds bind-on-equip weapons and armor, 3 days to sell, higher profit floors).

## Commands

| Command | What it does |
| --- | --- |
| `wowflip scan` | Fetch the auction house, update history, write the report |
| `wowflip scan --loop [--now]` | Keep scanning at :20 every hour |
| `wowflip report` | Rebuild the report from stored data without calling the API (use after changing settings) |
| `wowflip bankroll [gold]` | Show or set your current gold |
| `wowflip check` | Test credentials and the Forever API endpoints |
| `wowflip sync [--loop] [--force]` | Copy the latest flip list into the in-game addon on this PC |
| `wowflip serve [--with-scanner]` | Run the API that sync helpers on other PCs read from (port 8787 inside Docker) |
| `wowflip push-history --server URL [--replace]` | Copy this PC's scan history to the server (needs `WOWFLIP_API_TOKEN`) |

## How flips are scored

The rules follow the "Flip scoring rules" doc. In short, per unit, with B = buy price:

- **Market value (MV)** is the median of the item's hourly cheapest price over 14 days; **MV3** is the same over 3 days.
- **Resale target** T = 0.97 × min(MV, MV3).
- **Net profit** = T × 0.95 − B − expected lost deposits, where the deposit is 60% of the vendor price for a 24 hour listing and is lost only if the listing expires.
- **Buy** when the discount is at least 30%, profit is at least 10s per unit and 50s per flip, ROI is at least 25%, the item sells 5 or more a day near MV, it should sell within 2 days, and the flip costs at most 15% of your bankroll.
- **Skip** items with under 7 days of history, fewer than 5 auctions, one price point holding over 60% of the supply, a falling price (MV3 under 85% of MV), a sudden buyout and price jump, or prices that swing too much.
- **Last in, first out:** WoW Forever sells the newest listing first among equal prices, so listings already at your relist price do not count as ahead of you, and snapshot flips match the next listing instead of undercutting it. Set `newest_first_at_same_price = false` under `[market]` if that changes.
- **Rank** by net profit × quantity × min(1, daily sales ÷ quantity) ÷ (1 + volatility), roughly gold per day.

The early and snapshot rules are under `[market]` in `config.toml` (`ramp_start_days`, `ramp_extra_discount`, `snapshot_flips = false` to turn snapshot flips off, and so on).

Every threshold is a first guess and can be changed in `config.toml`. After a few weeks, compare `reports/flag_log.csv` with what actually sold and tune them.

## Things to know

- **The Forever API is undocumented.** Blizzard's official Game Data docs describe the retail API, whose auction paths (`/data/wow/connected-realm/...`) do not work for Forever. The scanner uses the paths community testers found: `/data/wow/ruleset/{id}/auctions/{house}` and `.../commodities` in the `dynamic-forever-us` namespace. These can change without notice; `wowflip check` is the quickest way to see if they still work.
- **Sales are estimated.** The API has no sales history or seller names. A listing that disappears while it still had hours left counts as sold, so cancellations are counted too and the estimate is an upper bound. That is why the rules ask for 5 sales a day and a 30% discount.
- **Vendor prices.** Item details, including the API's vendor price, are looked up when an item first appears and re-fetched every 7 days (`[items] refresh_days`). The vendor price the addon reads in game wins over the API's, and `items_override.csv` wins over both. In-game prices are re-read every time the addon shows a vendor flip or its tooltip.
- **Some items have no details.** About 43% of item ids returned 404 from the item endpoint in community tests. Those items are skipped because their type and vendor price are unknown. You can add them to `items_override.csv` (copy `items_override.example.csv`; `sell_price` is in copper), for example from an AHDB addon export.
- **The API vendor price is not trusted on its own.** It comes from the item endpoint's `sell_price`, which in Dec 2026 showed 2g 50s for several unrelated items that vendor for less. That is why vendor flips wait for the in-game price.
- **Item variants** such as random "of the Bear" suffixes are grouped under one item id. That does not matter for trade goods and consumables, but should be revisited before gear flips matter (above 200g).
- **Rate limits:** one scan makes 2 requests plus one per never-seen item (up to 1,000 on the first runs, cached forever after), well under Blizzard's usual limits.

## Running in Docker (TrueNAS)

The server image is published to `ghcr.io/hagel05/wowfauctionwealthbuilder:latest` on every push to `main`. The container scans once when it starts and then at :20 every hour, keeps all history in `/data`, and serves the API inside the container on port 8787. You choose which TrueNAS port (the "host port") that appears on; the examples below use `30087`. The addon never sees a port or address, and the sync helper on your PC only knows the one URL you give it, so you can change the port or put the server behind a reverse proxy later by changing that URL.

### Moving from the Windows PC to TrueNAS

These steps assume TrueNAS SCALE 24.10 or newer (apps run on Docker). Do them in this order. The PC keeps scanning as a backup until you turn it off in step 6.

**1. On the PC: collect what goes into the app.** In PowerShell:

```powershell
[Environment]::GetEnvironmentVariable("BLIZZARD_CLIENT_ID", "Machine")
[Environment]::GetEnvironmentVariable("BLIZZARD_CLIENT_SECRET", "Machine")
[guid]::NewGuid().ToString("N")
```

The first two print your Battle.net credentials (if they print nothing, try `"User"` instead of `"Machine"`). The third makes up a random API token. Keep the window open.

**2. On TrueNAS: create a dataset for the data.** Datasets, select your pool, **Add Dataset**, name it `wowflip`, set **Dataset Preset** to **Apps**, Save. Its path is `/mnt/<pool>/wowflip` (for example `/mnt/tank/wowflip`).

**3. On TrueNAS: install the app.** Apps, **Discover Apps**, **Custom App**, and fill in the form (anything not listed can stay as it is):

| Section | Field | Value |
| --- | --- | --- |
| Application name | Application Name | `wowflip` |
| Image Configuration | Repository | `ghcr.io/hagel05/wowfauctionwealthbuilder` |
| | Tag | `latest` |
| | Pull Policy | Always pull an image even if it is present on the host |
| Container Configuration | Entrypoint, Command | leave empty (the image scans hourly and serves the API by itself) |
| | Timezone | yours (only affects log times) |
| | Environment Variables | **Add** three: `BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET`, `WOWFLIP_API_TOKEN`, with the values from step 1 |
| | Restart Policy | Unless Stopped |
| Network Configuration | Ports | **Add**: Container Port `8787` (always), Host Port any free port, e.g. `30087`, TCP |
| Portal Configuration | | optional: **Add**, name `Report`, port = your host port, gives the app a Web UI button |
| Storage Configuration | Storage | **Add**: Type **Host Path**, Mount Path `/data`, Host Path `/mnt/<pool>/wowflip` |

Click **Install**. After a minute the app shows **Running**. The secrets live only in the app's settings on TrueNAS. ([`compose.yaml`](compose.yaml) is the same setup for **Install via YAML** or plain Docker.)

Check it from the PC: open `http://truenas.local:30087/health` (your host port) in a browser. You should see `{"ok": true, ...}`. If `truenas.local` doesn't load, use the IP address shown on the TrueNAS dashboard instead (for example `http://192.168.1.50:30087`) everywhere below.

**4. On the PC: move over in one command.** In PowerShell, in the repository folder:

```powershell
cd C:\Users\<you>\Workspace\WoWFAuctionWealthBuilder
powershell -ExecutionPolicy Bypass -File scripts\move_to_server.ps1 -Server http://truenas.local:30087 -Token "<token from step 1>"
```

The script updates the code, uploads `data\wowflip.sqlite` (all your scans, the item cache and sales history) to the server, which rebuilds its flip list from it, saves the server address and token in `.env`, and starts the **WoW Flip Sync** task, which runs at every logon, fetches the list every 5 minutes, writes it into the addon and sends your in-game gold back as the bankroll. The PC's own `data` folder is left alone as a backup, and its hourly **WoW Flip Scanner** task keeps running, so you can compare for a few days. It no longer updates the addon once the server address is in `.env`.

**5. In game:** `/reload`, then `/flip status` should show a scan from the last hour.

**6. Once you're happy the server works:** turn the PC's scanner off:

```powershell
Unregister-ScheduledTask -TaskName "WoW Flip Scanner" -Confirm:$false
```

To go back to the PC instead, run `Unregister-ScheduledTask -TaskName "WoW Flip Sync" -Confirm:$false` and delete the `WOWFLIP_SYNC_URL` line from `.env`.

If you ran the app for a while before step 4, the server already has a few scans of its own and refuses to overwrite a longer history; add `-Replace` to the command to replace it anyway. The server keeps its previous database as `wowflip.before-import-<time>.sqlite` in the dataset.

### Settings and maintenance

- **Settings:** put a `config.toml` in the dataset (the same format as `config.example.toml`) to change any rule; the scanner rereads it every hour. Environment variables in the app win over it: `WOWFLIP_REGION`, `WOWFLIP_RULESET_ID`, `WOWFLIP_HOUSE_ID`, `WOWFLIP_BANKROLL_GOLD`, `WOWFLIP_SCAN_MINUTE`, `WOWFLIP_INCLUDE_COMMODITIES`, `WOWFLIP_API_TOKEN`, `WOWFLIP_SERVER_PORT`. An `items_override.csv` goes in the dataset too.
- **Logs:** Apps, wowflip, **Logs**, or `scan.log` in the dataset.
- **Updates:** Apps, wowflip, **Update** (or Edit and Save) pulls the latest image.
- **Security:** with `WOWFLIP_API_TOKEN` set, everything except `/health` needs the token: the sync API, history uploads (refused entirely without a token) and the report page (open `/?token=<token>` once in a browser; a cookie remembers it). Do not forward the port on your router; use a reverse proxy with HTTPS instead (below).
- **Changing the port or address later:** on each PC, edit `WOWFLIP_SYNC_URL=` in the `.env` file in the repository folder, then sign out and in (or restart the "WoW Flip Sync" task).

### Behind Nginx Proxy Manager (HTTPS from anywhere)

The server needs nothing special behind a reverse proxy: it serves everything from `/`, never redirects and doesn't care about forwarded headers. In Nginx Proxy Manager, **Add Proxy Host**:

- **Details:** Domain Names `wowflip.yourdomain.com`, Scheme `http`, Forward Hostname/IP = your TrueNAS IP (e.g. `192.168.1.50`), Forward Port = your host port (e.g. `30087`). Tick **Block Common Exploits**. Leave Websockets off.
- **SSL:** request a new Let's Encrypt certificate, tick **Force SSL** and **HTTP/2 Support**.
- **Advanced:** paste the lines below, so a large history upload isn't cut off:

  ```nginx
  client_max_body_size 0;
  proxy_read_timeout 300s;
  proxy_send_timeout 300s;
  ```

- Don't add an NPM **Access List** with a password: the sync helper sends the API token in the same `Authorization` header that password would use. The token already protects everything except `/health`.

Then use `https://wowflip.yourdomain.com` as the `-Server` in step 4 (or later in `WOWFLIP_SYNC_URL`). The PC on your home network can also keep using the TrueNAS address directly; both work at the same time.

- **Without TrueNAS's app screen:** `docker compose -f compose.yaml up -d` from any machine with Docker, or `docker build -t wowflip .` to build the image yourself.
- **Copying history by hand** also works: stop the app, put `wowflip.sqlite` from the PC's `data` folder into the dataset, start the app. `wowflip push-history --server URL` does the same over the network.

## Troubleshooting

- **"credentials are missing"**: `BLIZZARD_CLIENT_ID` / `BLIZZARD_CLIENT_SECRET` are not set as environment variables (open a new PowerShell window after setting them) and there is no `.env` next to `config.toml`, or the names are misspelled.
- **The Flips panel says "No flip data yet"**: `wow_dir` is not set, or no scan has run since. Run `wowflip sync --force`, then `/reload`. The log says where it wrote `Data.lua`.
- **The panel does not appear**: check that WoWFlip is ticked in the AddOns list on the character screen (enable "Load out of date AddOns" if a patch changed the interface number), and try `/flip`.
- **"rejected the API credentials (HTTP 401)"**: the Client ID or Secret is wrong; create a new secret on the Battle.net developer site.
- **"Auction house 111 not found (404)"**: the Forever API paths changed. Run `wowflip check` and look at the house list it prints.
- **Logs** are in `data\scan.log` (and `data\task.log` for the scheduled task).

## Development

```bash
pip install -e ".[dev]"
pytest
```

The addon tests load the Lua addon with a stubbed WoW API and need `lua5.1` on the PATH (they are skipped without it; CI installs it).

The tests include the worked example from the scoring rules doc and an end-to-end run against a simulated auction house.
