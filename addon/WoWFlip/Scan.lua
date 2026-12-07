-- WoWFlip: a full Auction House scan from inside the game.
--
-- Uses the same call Auctioneer and TradeSkillMaster use for their full scan,
-- C_AuctionHouse.ReplicateItems: one request returns every listing on the
-- house, and Blizzard allows it once every 15 minutes. The addon then:
--   * re-checks the flips it already has against the live listings (sold out
--     ones drop off, quantities and costs update) and rebuilds the vendor list;
--   * keeps the scan in WoWFlipDB.scans (saved on /reload or logout), so the
--     sync helper can add it to the scanner's price history and rescore with
--     the full rules (new market and snapshot flips appear after that sync).
local ADDON, ns = ...

local COOLDOWN = 15 * 60  -- Blizzard: one ReplicateItems per 15 minutes
local WAIT_FOR = 60       -- seconds to wait for the AH to answer
local PER_TICK = 1000     -- listings read per frame, so the game doesn't freeze
local KEEP_SCANS = 4      -- scans kept for the sync helper (newest first)
local MIN_VENDOR_PROFIT = 1000 -- 10s, as the scanner's default

local scan -- the scan in progress: { phase, started, total, index, groups }
local button
local ticking -- a cooldown countdown timer is pending

local function Now() return ns.Now() end

local function Defer(fn, seconds)
    if C_Timer and C_Timer.After then C_Timer.After(seconds or 0, fn) else fn() end
end

local function CanReplicate()
    local api = C_AuctionHouse
    return api and api.ReplicateItems and api.GetNumReplicateItems and api.GetReplicateItemInfo
end

-- Seconds until Blizzard allows the next full scan (0 = now).
function ns.ScanCooldown()
    local last = WoWFlipDB and WoWFlipDB.lastReplicate or 0
    return math.max(0, last + COOLDOWN - Now())
end

function ns.ScanBusy()
    return scan ~= nil
end

---------------------------------------------------------------------------
-- Compact form of a scan: per item "unit:stack:count,unit:stack:count",
-- cheapest first. Small to save and quick for the sync helper to read.
---------------------------------------------------------------------------
function ns.EncodeGroups(groups)
    local out = {}
    for itemID, byKey in pairs(groups) do
        local rows = {}
        for key, n in pairs(byKey) do
            local unit, stack = key:match("^(%d+):(%d+)$")
            rows[#rows + 1] = { tonumber(unit), tonumber(stack), n }
        end
        table.sort(rows, function(a, b) return a[1] < b[1] or (a[1] == b[1] and a[2] < b[2]) end)
        local parts = {}
        for i, r in ipairs(rows) do parts[i] = r[1] .. ":" .. r[2] .. ":" .. r[3] end
        out[itemID] = table.concat(parts, ",")
    end
    return out
end

-- [itemID] = { {unit, stack, count}, ... } cheapest first.
function ns.DecodeScan(items)
    local out = {}
    for itemID, s in pairs(items or {}) do
        if type(s) == "string" then
            local rows = {}
            for u, q, n in s:gmatch("(%d+):(%d+):(%d+)") do
                rows[#rows + 1] = { tonumber(u), tonumber(q), tonumber(n) }
            end
            if #rows > 0 then out[tonumber(itemID) or itemID] = rows end
        end
    end
    return out
end

---------------------------------------------------------------------------
-- Refresh the loaded flips from live listings.
---------------------------------------------------------------------------
-- Vendor price for the full-scan vendor list: the price the game reported
-- before (WoWFlipDB.vendorPrices), else the feed's, else the client's item
-- cache. Rows built here then go through ns.CheckedVendor like the scanner's,
-- so only the game's own vendor price is ever shown or bought against.
local function SellPrice(itemID, known)
    local saved = WoWFlipDB.vendorPrices and WoWFlipDB.vendorPrices[itemID]
    if saved and type(saved.price) == "number" then return saved.price end
    if known[itemID] then return known[itemID] end
    if C_Item and C_Item.GetItemInfo then
        local ok, price = pcall(function() return select(11, C_Item.GetItemInfo(itemID)) end)
        if ok and type(price) == "number" and price > 0 then return price end
    end
    return nil
end

local function ItemName(itemID, fallback)
    if C_Item and C_Item.GetItemNameByID then
        local name = C_Item.GetItemNameByID(itemID)
        if name then return name end
    end
    return fallback or ("item " .. itemID)
end

-- Re-plan one flip from live listings at or under its buy_max. Keeps the
-- scanner's per-unit profit and adjusts it by how much cheaper or dearer the
-- live listings are. Returns false when nothing at that price is left.
local function Recheck(entry, byItem)
    if not entry.buy_max or not entry.quantity or entry.quantity <= 0 then return true end
    entry.planned = entry.planned or { quantity = entry.quantity, cost = entry.cost or 0, profit = entry.profit or 0 }
    local plan = entry.planned
    local want = plan.quantity
    local netEach = plan.profit / want
    local avgEach = plan.cost / want
    local got, cost, profit, buys = 0, 0, 0, {}
    for _, r in ipairs(byItem[entry.item_id] or {}) do
        local unit, stack, n = r[1], r[2], r[3]
        if unit > entry.buy_max or got >= want then break end
        local take = math.min(stack * n, want - got)
        got, cost = got + take, cost + take * unit
        profit = profit + take * (netEach + avgEach - unit)
        buys[#buys + 1] = { unit, take }
    end
    if got == 0 then return false end
    entry.quantity, entry.cost, entry.profit, entry.buys = got, cost, math.floor(profit), buys
    entry.live = true
    return true
end

local function VendorRows(byItem, feed)
    local known, names = {}, {}
    for _, v in ipairs(feed.vendor or {}) do
        known[v.item_id], names[v.item_id] = v.vendor_price, v.name
    end
    local budget = feed.bankroll
    local minProfit = feed.min_vendor_profit or MIN_VENDOR_PROFIT
    local out = {}
    for itemID, rows in pairs(byItem) do
        local sell = SellPrice(itemID, known)
        if sell and rows[1][1] < sell then
            local qty, cost, buys = 0, 0, {}
            for _, r in ipairs(rows) do
                local unit = r[1]
                if unit >= sell then break end
                local took = 0
                for _ = 1, r[3] do
                    if budget and cost + unit * r[2] > budget then break end
                    qty, cost, took = qty + r[2], cost + unit * r[2], took + r[2]
                end
                if took > 0 then buys[#buys + 1] = { unit, took } end
            end
            local profit = sell * qty - cost
            if qty > 0 and profit >= minProfit then
                out[#out + 1] = {
                    item_id = itemID, name = ItemName(itemID, names[itemID]), vendor_price = sell,
                    buy_max = sell - 1, quantity = qty, cost = cost, profit = profit, buys = buys, live = true,
                }
            end
        end
    end
    table.sort(out, function(a, b) return a.profit > b.profit end)
    while #out > 100 do table.remove(out) end
    return out
end

-- Apply a decoded scan to the loaded feed. Returns counts for the chat line.
function ns.ApplyScan(byItem, takenAt)
    local feed = ns.feed
    if not feed then return nil end
    local gone = 0
    for _, key in ipairs({ "flips", "snapshot", "hold" }) do
        local list = feed[key]
        if type(list) == "table" then
            local keep = {}
            for _, entry in ipairs(list) do
                if Recheck(entry, byItem) then keep[#keep + 1] = entry else gone = gone + 1 end
            end
            feed[key] = keep
        end
    end
    feed.vendor = VendorRows(byItem, feed)
    feed.live_at = takenAt
    ns.liveAt = takenAt
    ns.LoadFeed() -- re-index (feed is the same table as WoWFlipData_Feed)
    local vendor = ns.VendorList and #ns.VendorList() or #feed.vendor -- at the game's prices
    return { gone = gone, flips = #feed.flips, snapshot = #(feed.snapshot or {}), vendor = vendor }
end

---------------------------------------------------------------------------
-- The scan itself.
---------------------------------------------------------------------------
local function UpdateButton()
    if not button then return end
    if scan then
        if scan.phase == "wait" then
            button:SetText("Waiting")
        else
            button:SetText(math.floor(100 * scan.index / math.max(1, scan.total)) .. "%")
        end
        button:SetEnabled(false)
        return
    end
    local wait = ns.ScanCooldown()
    if wait > 0 then
        button:SetText(math.ceil(wait / 60) .. "m")
        button:SetEnabled(false)
        if not ticking and C_Timer and C_Timer.After then
            ticking = true
            C_Timer.After(math.min(wait, 30), function() ticking = false; UpdateButton() end)
        end
    else
        button:SetText("Scan")
        button:SetEnabled(ns.ahOpen and true or false)
    end
end
ns.UpdateScanButton = UpdateButton

local function Finish(ok, msg)
    scan = nil
    if msg then ns.Print(msg) end
    UpdateButton()
    if ok and ns.RefreshPanel then ns.RefreshPanel() end
end

local function Save(groups, total, takenAt)
    local faction = UnitFactionGroup and UnitFactionGroup("player") or nil
    local record = {
        taken_at = takenAt, listings = total, faction = faction,
        character = ns.CharacterKey(), items = ns.EncodeGroups(groups),
    }
    local scans = WoWFlipDB.scans
    table.insert(scans, 1, record)
    while #scans > KEEP_SCANS do table.remove(scans) end
    return record
end

local function Done()
    local s = scan
    local takenAt = Now()
    local record = Save(s.groups, s.listings, takenAt)
    local items = 0
    for _ in pairs(record.items) do items = items + 1 end
    local counts = ns.ApplyScan(ns.DecodeScan(record.items), takenAt)
    local msg = "Scanned " .. s.listings .. " listings of " .. items .. " items."
    if counts then
        msg = msg .. " " .. counts.flips .. " market and " .. counts.snapshot .. " snapshot flips still there" ..
            (counts.gone > 0 and (", " .. counts.gone .. " sold out") or "") .. "; " .. counts.vendor ..
            " vendor flips."
    end
    Finish(true, msg .. " /reload to send it to the scanner for fresh flips.")
end

local function ReadChunk()
    local s = scan
    if not s or s.phase ~= "read" then return end
    if not ns.ahOpen then
        return Finish(false, "Scan stopped: the Auction House closed. Nothing was saved.")
    end
    local api = C_AuctionHouse
    local last = math.min(s.total, s.index + PER_TICK)
    for i = s.index, last - 1 do
        -- name, texture, count, quality, usable, level, levelType, minBid, minIncrement,
        -- buyoutPrice, bidAmount, highBidder, bidder, owner, ownerFull, saleStatus, itemID
        local _, _, count, _, _, _, _, _, _, buyout, _, _, _, _, _, _, itemID = api.GetReplicateItemInfo(i)
        count = tonumber(count) or 0
        buyout = tonumber(buyout) or 0
        if itemID and count > 0 and buyout > 0 then -- bid-only listings are skipped, as by the scanner
            local unit = math.ceil(buyout / count)
            local byKey = s.groups[itemID]
            if not byKey then byKey = {}; s.groups[itemID] = byKey end
            local key = unit .. ":" .. count
            byKey[key] = (byKey[key] or 0) + 1
            s.listings = s.listings + 1
        end
    end
    s.index = last
    UpdateButton()
    if s.index >= s.total then return Done() end
    Defer(ReadChunk)
end

local function StartReading()
    local s = scan
    if not s or s.phase ~= "wait" then return end
    s.total = C_AuctionHouse.GetNumReplicateItems() or 0
    if s.total <= 0 then return end
    s.phase, s.index = "read", 0
    ReadChunk()
end

local function WaitForAnswer()
    local s = scan
    if not s or s.phase ~= "wait" then return end
    if (C_AuctionHouse.GetNumReplicateItems() or 0) > 0 then return StartReading() end
    if not ns.ahOpen then
        return Finish(false, "Scan stopped: the Auction House closed.")
    end
    if Now() - s.started >= WAIT_FOR then
        return Finish(false, "The Auction House didn't send a full scan. Blizzard allows one every 15 minutes " ..
            "(including scans by other addons); try again later.")
    end
    Defer(WaitForAnswer, 1)
end

function ns.StartScan()
    if scan then return ns.Print("A scan is already running.") end
    if not ns.ahOpen then return ns.Print("Open the Auction House first, then scan.") end
    if not CanReplicate() then
        return ns.Print("This game client has no full-scan call (C_AuctionHouse.ReplicateItems).")
    end
    local wait = ns.ScanCooldown()
    if wait > 0 then
        return ns.Print("Blizzard allows one full scan every 15 minutes. Next one in " ..
            math.ceil(wait / 60) .. " min.")
    end
    scan = { phase = "wait", started = Now(), total = 0, index = 0, listings = 0, groups = {} }
    WoWFlipDB.lastReplicate = Now()
    ns.Print("Scanning the whole Auction House. Keep the AH window open; this takes a few seconds.")
    UpdateButton()
    C_AuctionHouse.ReplicateItems()
    Defer(WaitForAnswer, 1)
end

---------------------------------------------------------------------------
-- Wiring: Scan button on the panel, /flip scan, events.
---------------------------------------------------------------------------
local function EnsureButton()
    local panel = WoWFlipPanel
    if button or not panel then return end
    button = CreateFrame("Button", nil, panel, "UIPanelButtonTemplate")
    button:SetSize(64, 20)
    button:SetPoint("TOPRIGHT", panel, "TOPRIGHT", -30, -8)
    button:SetText("Scan")
    button:SetScript("OnClick", function() ns.StartScan() end)
    button:SetScript("OnEnter", function(self)
        if not GameTooltip then return end
        GameTooltip:SetOwner(self, "ANCHOR_LEFT")
        GameTooltip:SetText("Scan the whole Auction House")
        GameTooltip:AddLine("Re-checks these flips against live prices and rebuilds the vendor list. " ..
            "/reload afterwards to send the scan to the scanner for fresh flips.", 1, 1, 1, true)
        GameTooltip:AddLine("Blizzard allows one full scan every 15 minutes.", 0.6, 0.8, 1, true)
        GameTooltip:Show()
    end)
    button:SetScript("OnLeave", function() if GameTooltip then GameTooltip:Hide() end end)
    panel.scanButton = button
    UpdateButton()
end

local showPanel = ns.ShowPanel
ns.ShowPanel = function(...)
    showPanel(...)
    EnsureButton()
    UpdateButton()
end

local refresh = ns.RefreshPanel
ns.RefreshPanel = function(...)
    refresh(...)
    local panel = WoWFlipPanel
    if ns.liveAt and ns.feed and panel and panel:IsShown() and panel.status then
        panel.status:SetText((panel.status:GetText() or "") .. "  ·  live " .. ns.Ago(Now() - ns.liveAt))
    end
end

local slash = SlashCmdList and SlashCmdList.WOWFLIP
if slash then
    SlashCmdList.WOWFLIP = function(msg)
        local m = (msg or ""):lower():gsub("^%s+", ""):gsub("%s+$", "")
        if m == "scan" then return ns.StartScan() end
        slash(msg)
        if m ~= "" and m ~= "show" and m ~= "toggle" and m ~= "auto" and m ~= "left" and m ~= "right"
            and m ~= "tooltip" and m ~= "status" and not m:match("^length") then
            ns.Print("/flip scan  scan the whole AH now (AH open; once per 15 min)")
        end
    end
end

local events = CreateFrame("Frame")
events:RegisterEvent("ADDON_LOADED")
events:RegisterEvent("AUCTION_HOUSE_CLOSED")
events:RegisterEvent("REPLICATE_ITEM_LIST_UPDATE")
events:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" and arg1 == ADDON then
        WoWFlipDB.scans = type(WoWFlipDB.scans) == "table" and WoWFlipDB.scans or {}
        -- After a /reload the data addon still holds the hourly list; re-apply
        -- the newer in-game scan until the sync helper brings a rescored one.
        local last = WoWFlipDB.scans[1]
        if last and ns.feed and (last.taken_at or 0) > (ns.feed.generated_at or 0) then
            ns.ApplyScan(ns.DecodeScan(last.items), last.taken_at)
        end
    elseif event == "REPLICATE_ITEM_LIST_UPDATE" then
        StartReading()
    elseif event == "AUCTION_HOUSE_CLOSED" then
        UpdateButton()
    end
end)
