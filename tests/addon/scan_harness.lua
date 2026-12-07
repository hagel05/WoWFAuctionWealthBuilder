-- The in-game AH scan (Scan.lua) in plain Lua 5.1 with a stubbed WoW API.
-- Usage: lua5.1 scan_harness.lua <addon dir> <Data.lua path>
local addonDir, dataPath = arg[1], arg[2]

local function Obj()
    local o = { _shown = false, _scripts = {}, _events = {} }
    return setmetatable(o, { __index = function(t, k)
        return function(self, ...)
            local a = { ... }
            if k == "Show" then self._shown = true
            elseif k == "Hide" then self._shown = false
            elseif k == "SetEnabled" then self._enabled = a[1] and true or false
            elseif k == "IsEnabled" then return self._enabled ~= false
            elseif k == "SetShown" then self._shown = a[1] and true or false
            elseif k == "IsShown" then return self._shown
            elseif k == "SetScript" or k == "HookScript" then self._scripts[a[1]] = a[2]
            elseif k == "SetText" then self._text = a[1]
            elseif k == "GetText" then return self._text
            elseif k == "CreateFontString" or k == "CreateTexture" then return Obj()
            elseif k == "RegisterEvent" then self._events[a[1]] = true
            end
        end
    end })
end

frames = {}
function CreateFrame(kind, name)
    local f = Obj()
    table.insert(frames, f)
    if name then _G[name] = f end
    return f
end
UIParent, GameTooltip, DEFAULT_CHAT_FRAME = Obj(), Obj(), Obj()
local chat = {}
DEFAULT_CHAT_FRAME.AddMessage = function(_, m) table.insert(chat, m) end
local function lastChat() return chat[#chat] or "" end
SlashCmdList = {}
local NOW = 1800000000 + 1200
function GetServerTime() return NOW end
function GetMoney() return 25 * 10000 end
function UnitName() return "Matt" end
function GetRealmName() return "Dreamscythe" end
function UnitFactionGroup() return "Alliance" end
function strtrim(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end
TooltipDataProcessor = { AddTooltipPostCall = function() end }
Enum = { TooltipDataType = { Item = 0 } }
C_Item = {
    GetItemNameByID = function() return nil end,
    -- 11th return is the vendor sell price
    GetItemInfo = function(id)
        if id == 2770 then return "Copper Ore", nil, 1, 1, 1, "", "", 20, "", 0, 50 end
        return nil
    end,
}

-- Timers run when the test says so, like frames passing.
local timers = {}
C_Timer = { After = function(_, fn) table.insert(timers, fn) end }
local function runTimers(max)
    local n = 0
    while #timers > 0 and n < (max or 10000) do
        local fn = table.remove(timers, 1)
        fn()
        n = n + 1
    end
    return n
end

-- The AH's full-scan list.
local replicate, replicateCalls = {}, 0
local function L(itemID, count, buyout) table.insert(replicate, { count, buyout, itemID }) end
C_AuctionHouse = {
    ReplicateItems = function() replicateCalls = replicateCalls + 1 end,
    GetNumReplicateItems = function() return #replicate end,
    GetReplicateItemInfo = function(i)
        local r = replicate[i + 1] -- 0-based like the real API
        return "name", 0, r[1], 1, true, 1, 0, 0, 0, r[2], 0, false, nil, "Seller", nil, 0, r[3], true
    end,
}

local function check(cond, msg)
    if not cond then error("FAIL: " .. msg, 2) end
end

dofile(dataPath)
local ns = {}
local toc = io.open(addonDir .. "/WoWFlip.toc"):read("*a")
for file in toc:gmatch("\n([%w_]+%.lua)") do
    assert(loadfile(addonDir .. "/" .. file))("WoWFlip", ns)
end
local function fire(event, arg1)
    for _, f in ipairs(frames) do
        if f._events[event] and f._scripts.OnEvent then f._scripts.OnEvent(f, event, arg1) end
    end
end

fire("ADDON_LOADED", "WoWFlip")
check(type(WoWFlipDB.scans) == "table" and #WoWFlipDB.scans == 0, "scan list created")
local flip = ns.feed.flips[1]
check(flip.item_id == 2447 and flip.buy_max == 1100 and flip.quantity == 8, "sample flip loaded")

-- Needs the AH open.
SlashCmdList.WOWFLIP("scan")
check(lastChat():find("Open the Auction House"), "scan needs the AH: " .. lastChat())
check(replicateCalls == 0, "no scan without the AH")

AuctionHouseFrame = Obj()
AuctionHouseFrame._shown = true
fire("AUCTION_HOUSE_SHOW")
local btn = WoWFlipPanel and WoWFlipPanel.scanButton
check(btn and btn._text == "Scan" and btn:IsEnabled(), "Scan button on the panel")

-- Live listings: the herb flip is partly still there, the snapshot flip sold
-- out, copper ore is under vendor price in bulk, one bid-only listing.
L(2447, 1, 1000); L(2447, 1, 1000); L(2447, 1, 1000); L(2447, 1, 1200); L(2447, 1, 1200)
for _ = 1, 2480 do L(2770, 5, 200) end
L(999, 1, 0)
btn._scripts.OnClick(btn)
check(replicateCalls == 1, "asks the AH for a full scan")
check(WoWFlipDB.lastReplicate == NOW, "remembers when, for the 15 minute limit")
check(btn._text == "Waiting" and not btn:IsEnabled(), "button shows the scan is running")
runTimers(1) -- first wait tick sees the list and starts reading
check(btn._text:find("%%$"), "button shows progress: " .. tostring(btn._text))
runTimers()

local saved = WoWFlipDB.scans[1]
check(saved and saved.taken_at == NOW and saved.listings == 2485, "scan saved: " .. tostring(saved and saved.listings))
check(saved.items[2447] == "1000:1:3,1200:1:2", "herb listings packed: " .. tostring(saved.items[2447]))
check(saved.items[2770] == "40:5:2480", "ore listings packed: " .. tostring(saved.items[2770]))
check(saved.items[999] == nil, "bid-only listings skipped")
check(saved.faction == "Alliance" and saved.character == "Matt - Dreamscythe", "scan says whose AH")

check(#ns.feed.flips == 1 and ns.feed.flips[1].quantity == 3 and ns.feed.flips[1].cost == 3000,
    "flip re-planned from live listings: " .. tostring(ns.feed.flips[1].quantity))
check(ns.feed.flips[1].profit == 1800, "profit adjusted for live prices: " .. tostring(ns.feed.flips[1].profit))
check(ns.feed.flips[1].buys[1][1] == 1000 and ns.feed.flips[1].buys[1][2] == 3, "buys list updated")
check(#ns.feed.snapshot == 0, "sold-out flip dropped")
local v = ns.feed.vendor[1]
check(v and v.item_id == 2770 and v.quantity == 7500 and v.cost == 300000 and v.profit == 75000,
    "vendor flips rebuilt within bankroll: " .. tostring(v and v.quantity))
check(v.buys and v.buys[1][1] == 40 and v.buys[1][2] == 7500, "vendor row lists what to buy")
local shown = ns.VendorList()
check(#shown == 1 and shown[1].vendor_price == 50, "vendor row passes the in-game vendor price check")
check(WoWFlipDB.vendorPrices[2770] and WoWFlipDB.vendorPrices[2770].price == 50, "game vendor price saved for the sync")
check(ns.flipsByItem[2447] == ns.feed.flips[1] and ns.snapshotByItem[2589] == nil, "lookups re-indexed")
check(lastChat():find("Scanned 2485 listings") and lastChat():find("%d sold out"), "chat summary: " .. lastChat())
check(WoWFlipPanel.status._text:find("live just now"), "panel says it is live: " .. tostring(WoWFlipPanel.status._text))

-- Blizzard's 15 minute limit.
check(btn._text == "15m" and not btn:IsEnabled(), "button counts down: " .. tostring(btn._text))
SlashCmdList.WOWFLIP("scan")
check(lastChat():find("one full scan every 15 minutes"), "second scan refused: " .. lastChat())
check(replicateCalls == 1, "no second ReplicateItems call")

-- /reload: the data addon brings the hourly list back; the newer in-game scan is re-applied.
dofile(dataPath)
fire("ADDON_LOADED", "WoWFlip")
check(ns.feed.flips[1].quantity == 3 and #ns.feed.snapshot == 0, "in-game scan re-applied after /reload")

-- Closing the AH mid-scan stops it and saves nothing.
NOW = NOW + 16 * 60
fire("AUCTION_HOUSE_SHOW")
check(btn._text == "Scan" and btn:IsEnabled(), "button ready again after 15 minutes")
ns.StartScan()
runTimers(1)
fire("AUCTION_HOUSE_CLOSED")
runTimers()
check(#WoWFlipDB.scans == 1, "aborted scan not saved")
check(lastChat():find("Auction House closed"), "says why it stopped: " .. lastChat())

-- No answer from the AH (e.g. another addon scanned in the last 15 minutes).
NOW = NOW + 16 * 60
replicate = {}
fire("AUCTION_HOUSE_SHOW")
ns.StartScan()
for _ = 1, 70 do
    NOW = NOW + 1
    runTimers(1)
end
check(not ns.ScanBusy() and lastChat():find("didn't send a full scan"), "gives up after a minute: " .. lastChat())

-- Older scans roll off; four are kept for the sync helper.
for i = 1, 5 do
    NOW = NOW + 16 * 60
    replicate = {}
    L(2447, 1, 900 + i)
    ns.StartScan()
    runTimers()
end
check(#WoWFlipDB.scans == 4 and WoWFlipDB.scans[1].items[2447] == "905:1:1", "keeps the newest four scans")
print("OK")
