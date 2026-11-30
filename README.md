# WoW Forever Auction House flip scanner

Scans the WoW Forever Auction House once an hour through Blizzard's Battle.net API and writes a ranked list of listings worth buying and reselling, sized for a small bankroll that should grow steadily.

It is set up for **US, Normal ruleset, Alliance** (house 111), at 20 minutes past each hour.

## What you get each hour

`reports/latest.html` opens in any browser and shows:

- **Vendor flips:** listings priced below what a vendor pays for the item, grouped per item and shown only when the total profit is at least 10 silver (`min_vendor_profit`). Buy them and sell to any vendor; there are no auction house fees, so these are risk-free.
- **Market flips:** listings well below the item's usual price. For each one it lists which listings to buy (quantity at price), what to relist at for 24 hours, the expected profit after the 5% cut and deposits, and how many days it should take to sell.
- **Reagents to hold:** crafting and spell reagents trading well under their usual price that show signs of climbing back. Buy them, keep them in the bank, and sell once the price recovers (see [Reagents to hold](#reagents-to-hold)).
- **Skipped deals:** cheap listings that failed a rule, with the reason, so you can see what the scanner is avoiding.

`reports/latest.csv` holds the same list, and `reports/flag_log.csv` keeps every flag ever raised so the rules can be tuned later.

**You get flips from the first scan, and they get safer as history builds:**

| History | What you get |
| --- | --- |
| From the first scan | **Vendor flips**, and **snapshot flips** (riskier): an item whose cheapest listings are at least 30% under the median of its other listings. There is no sales history yet, so these use a smaller bankroll share (10% per flip), a 30% ROI floor, need 8+ other listings and never buy more than a quarter of the supply. |
| From day 2 | **Early market flips**, marked "early": the normal rules, but stricter. At day 2 the discount and ROI floors are 15 points higher, the item must sell twice as often, and a flip may use only half the usual share of bankroll. These ease off day by day. |
| From day 7 | **Market flips** on the normal rules below. Snapshot flips continue only for items with under 2 days of history, such as ones newly listed. |
| From day 10 | **Reagents to hold**, judged against each reagent's usual price over 4 weeks. |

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
- **Hold** tab: reagents to buy now and sell later, tagged "hold". Each row shows the most to pay and the price to sell near once it recovers; hover it for the usual price and the reasons it was picked. Buy works as for flips, capped at 10% of your bankroll per reagent. Bought reagents show up on the Sell tab; list them when the price is back.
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

Commands: `/flip` shows or hides the panel, `/flip left` or `/flip right` docks it on that side, `/flip auto` turns opening with the AH on or off, `/flip tooltip` turns the tooltip lines on or off, `/flip length 2|8|24` sets the default auction length for List, and `/flip status` says when the data was scanned.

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

## Reagents to hold

Flips sell again within a day or two at today's market price. Holds are slower: a reagent is bought while it is unusually cheap and sold when its price climbs back to normal, which can take days. The scanner flags one when all of these are true:

- It is a reagent (item class Trade Goods, Reagent or Tradeskill) and not soulbound.
- It has at least 10 days of history and sells at least 3 a day, so it will be easy to sell later.
- The listings to buy are at least 20% under its **usual price**: the median hourly cheapest price over 28 days.
- It is not still dropping fast (the last 2 days are not more than 10% under days 3 to 7).
- At least **two** signs that it will climb:
  - **Supply drying up:** units listed over the last 3 days are 20% or more under the usual amount.
  - **Sales rising:** sales per day over the last week are 20% or more above the weeks before.
  - **Price bouncing:** the last 24 hours are 5% or more above the cheapest day this week.
  - **Watch list:** the item is in `hold_watch_items`. The API can't know what upcoming content will need, so if you hear a reagent will matter (a new phase, raid or recipe), add its item id there.
- After the 5% cut, it still makes 25% ROI and 50s per pick when sold just under the usual price, counting the deposit as if half of the relists expire.

To keep most of your gold free for quick flips, each pick may use at most 10% of your bankroll and all picks together at most 30%. If an item is also a flip this hour, it is listed as a flip only. Picks are ranked by expected profit, weighted by how many signs agree and how steady the price is.

All of these are first guesses and live under `[market]` in `config.toml` (`hold_min_discount`, `hold_pick_share`, `hold_watch_items`, `hold_picks = false` to turn them off, and so on).

## Things to know

- **The Forever API is undocumented.** Blizzard's official Game Data docs describe the retail API, whose auction paths (`/data/wow/connected-realm/...`) do not work for Forever. The scanner uses the paths community testers found: `/data/wow/ruleset/{id}/auctions/{house}` and `.../commodities` in the `dynamic-forever-us` namespace. These can change without notice; `wowflip check` is the quickest way to see if they still work.
- **Sales are estimated.** The API has no sales history or seller names. A listing that disappears while it still had hours left counts as sold, so cancellations are counted too and the estimate is an upper bound. That is why the rules ask for 5 sales a day and a 30% discount.
- **Some items have no details.** About 43% of item ids returned 404 from the item endpoint in community tests. Those items are skipped because their type and vendor price are unknown. You can add them to `items_override.csv` (copy `items_override.example.csv`; `sell_price` is in copper), for example from an AHDB addon export.
- **Vendor price** comes from the item endpoint's `sell_price`. In the first live scan (27 Nov 2026) every item that resolved had one.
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
