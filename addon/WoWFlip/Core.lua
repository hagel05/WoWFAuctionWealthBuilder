-- WoWFlip: loads the flip feed, records gold for the bankroll, handles events.
local ADDON, ns = ...

ns.flipsByItem, ns.vendorByItem, ns.snapshotByItem = {}, {}, {}
ns.feed = nil

local OLD_AFTER = 90 * 60 -- a scan older than this is flagged as stale

local function Now()
    return (GetServerTime and GetServerTime()) or time()
end
ns.Now = Now

-- Index the feed written by the sync helper (WoWFlipData addon).
function ns.LoadFeed()
    local feed = WoWFlipData_Feed
    ns.flipsByItem, ns.vendorByItem, ns.snapshotByItem = {}, {}, {}
    if type(feed) ~= "table" or feed.version ~= 1 then
        ns.feed = nil
        return
    end
    ns.feed = feed
    feed.flips = feed.flips or {}
    feed.vendor = feed.vendor or {}
    feed.prices = feed.prices or {}
    feed.snapshot = feed.snapshot or {} -- riskier flips from current listings only
    for _, f in ipairs(feed.flips) do ns.flipsByItem[f.item_id] = f end
    for _, v in ipairs(feed.vendor) do ns.vendorByItem[v.item_id] = v end
    for _, f in ipairs(feed.snapshot) do ns.snapshotByItem[f.item_id] = f end
end

-- Vendor prices come from the game itself. The scanner's price comes from the
-- Battle.net item API, which is wrong for some WoW Forever items, so every
-- vendor flip is re-checked here before it is shown or bought.
local function ItemInfo(itemID)
    local fn = (C_Item and C_Item.GetItemInfo) or GetItemInfo
    if not fn then return nil end
    local ok, name, _, _, _, _, _, _, _, _, _, sell = pcall(fn, itemID)
    if ok and name and type(sell) == "number" then return sell end
    return nil
end

-- The vendor sell price (copper) the game reports, or nil while the client
-- hasn't loaded the item yet (GET_ITEM_INFO_RECEIVED follows). Prices are
-- saved so the sync helper can send them to the scanner.
function ns.GameSellPrice(itemID)
    if not itemID then return nil end
    local prices = WoWFlipDB and WoWFlipDB.vendorPrices
    local sell = ItemInfo(itemID)
    if sell then
        local rec = prices and prices[itemID]
        if prices and (not rec or rec.price ~= sell) then
            prices[itemID] = { price = sell, seen = Now() }
        end
        return sell
    end
    if C_Item and C_Item.RequestLoadItemDataByID then pcall(C_Item.RequestLoadItemDataByID, itemID) end
    local rec = prices and prices[itemID]
    return rec and rec.price or nil
end

-- A feed vendor row redone with the game's vendor price, or nil if it is not
-- a flip at that price. Second result: true when the price isn't known yet.
function ns.CheckedVendor(v)
    local price = ns.GameSellPrice(v.item_id)
    if not price then return nil, true end
    if price == v.vendor_price then return v end
    local e = {}
    for k, val in pairs(v) do e[k] = val end
    e.vendor_price, e.buy_max, e.confirmed = price, price - 1, true
    if v.buys and #v.buys > 0 then
        local qty, cost, buys = 0, 0, {}
        for _, b in ipairs(v.buys) do
            if b[1] < price then
                qty, cost = qty + b[2], cost + b[1] * b[2]
                buys[#buys + 1] = b
            end
        end
        e.quantity, e.cost, e.buys = qty, cost, buys
    elseif (v.buy_max or 0) >= price then
        return nil -- an older feed without listings: can't tell which are still under
    end
    e.profit = price * e.quantity - e.cost
    local floor = (ns.feed and ns.feed.min_vendor_profit) or 1
    if e.quantity <= 0 or e.profit < floor then return nil end
    return e
end

-- Vendor flips at the game's prices, best first, and how many are still
-- waiting for the client to load the item.
function ns.VendorList()
    local out, waiting = {}, 0
    for _, v in ipairs(ns.feed and ns.feed.vendor or {}) do
        local e, unknown = ns.CheckedVendor(v)
        if e then
            out[#out + 1] = e
        elseif unknown then
            waiting = waiting + 1
        end
    end
    table.sort(out, function(a, b) return a.profit > b.profit end)
    return out, waiting
end

-- The data addon is load-on-demand, so WoWFlip loads it itself and can say
-- exactly why when that fails (turned off, folder not seen, out of date).
local DATA = "WoWFlipData"

local function AddOnAPI()
    local A = C_AddOns or {}
    return {
        info = A.GetAddOnInfo or GetAddOnInfo,
        loaded = A.IsAddOnLoaded or IsAddOnLoaded,
        enable = A.EnableAddOn or EnableAddOn,
        load = A.LoadAddOn or LoadAddOn,
    }
end

local REASONS = {
    MISSING = "WoW doesn't see the WoWFlipData folder. Quit WoW completely and start it again (/reload " ..
        "doesn't find new addon folders). If it's still missing, compare the scan's \"In-game addon updated\" " ..
        "path with your WoW folder.",
    DISABLED = "WoWFlip Data was turned off in the AddOns list. It's on now: type /reload.",
    INTERFACE_VERSION = "WoWFlip Data is marked out of date. Tick \"Load out of date AddOns\" in the AddOns " ..
        "list at character select, then log in again.",
    NOT_DEMAND_LOADED = "WoWFlip Data is an older copy. Run a scan (or `wowflip sync --force`), then quit and " ..
        "restart WoW.",
}

function ns.EnsureData()
    ns.dataProblem = nil
    if WoWFlipData_Feed ~= nil then return true end
    local api = AddOnAPI()
    local loaded = api.loaded and api.loaded(DATA)
    if not loaded and api.info then
        local name, _, _, _, reason = api.info(DATA)
        if not name or reason == "MISSING" then
            ns.dataProblem = REASONS.MISSING
            return false
        end
    end
    if not loaded and api.load then
        if api.enable then pcall(api.enable, DATA) end
        local ok, why = api.load(DATA)
        if not ok then
            ns.dataProblem = REASONS[why or ""] or ("Couldn't load WoWFlip Data (" .. tostring(why) .. ").")
            return false
        end
    end
    if WoWFlipData_Feed == nil then
        ns.dataProblem = "WoWFlip Data has no scan in it yet. Run `wowflip scan` with [addon] wow_dir set " ..
            "(its last line should say \"In-game addon updated\"), then /reload."
        return false
    end
    return true
end

function ns.FeedAge()
    if not ns.feed or not ns.feed.generated_at then return nil end
    return Now() - ns.feed.generated_at
end

function ns.FeedIsOld()
    local age = ns.FeedAge()
    return age ~= nil and age > OLD_AFTER
end

-- Rows the player crossed off stay hidden until a newer scan arrives.
function ns.IsDone(itemID)
    local done = WoWFlipDB.done
    return ns.feed ~= nil and done.generated_at == ns.feed.generated_at and done.items[itemID] == true
end

function ns.ToggleDone(itemID)
    if not ns.feed then return end
    local done = WoWFlipDB.done
    if done.generated_at ~= ns.feed.generated_at then
        done.generated_at, done.items = ns.feed.generated_at, {}
    end
    done.items[itemID] = (not done.items[itemID]) or nil
end

-- The sync helper reads this to keep the scanner's bankroll current.
function ns.RecordGold()
    if not GetMoney then return end
    local money = GetMoney()
    if type(money) ~= "number" then return end -- e.g. a hidden value
    local faction = UnitFactionGroup and UnitFactionGroup("player") or nil
    WoWFlipDB.chars[ns.CharacterKey()] = { gold = money, seen = Now(), faction = faction }
end

local function InitDB()
    WoWFlipDB = type(WoWFlipDB) == "table" and WoWFlipDB or {}
    local db = WoWFlipDB
    db.chars = type(db.chars) == "table" and db.chars or {}
    db.done = type(db.done) == "table" and db.done or {}
    db.done.items = type(db.done.items) == "table" and db.done.items or {}
    db.settings = type(db.settings) == "table" and db.settings or {}
    -- Flip items bought through the panel, so the Sell tab knows what to list
    -- and what they cost: [itemID] = { qty, cost, relist, name, at }
    db.bought = type(db.bought) == "table" and db.bought or {}
    -- Vendor sell prices read in game: [itemID] = { price, seen }
    db.vendorPrices = type(db.vendorPrices) == "table" and db.vendorPrices or {}
    local s = db.settings
    if s.panel == nil then s.panel = true end -- show the panel with the AH
    if s.tooltip == nil then s.tooltip = true end
    if s.side ~= "left" then s.side = "right" end
    if s.tab ~= "vendor" and s.tab ~= "snapshot" and s.tab ~= "sell" then s.tab = "market" end
    if s.hours ~= 2 and s.hours ~= 8 and s.hours ~= 24 then s.hours = nil end -- listing length
end

local events = CreateFrame("Frame")
events:RegisterEvent("ADDON_LOADED")
events:RegisterEvent("PLAYER_LOGIN")
events:RegisterEvent("AUCTION_HOUSE_SHOW")
events:RegisterEvent("AUCTION_HOUSE_CLOSED")
events:RegisterEvent("PLAYER_MONEY")
events:RegisterEvent("GET_ITEM_INFO_RECEIVED")
events:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" and arg1 == ADDON then
        InitDB()
        ns.EnsureData()
        ns.LoadFeed()
    elseif event == "PLAYER_LOGIN" then
        ns.RecordGold()
        ns.VendorList() -- asks the client for the vendor flip items' real prices
        if ns.feed then
            local msg = #ns.feed.flips .. " market flips, " .. #ns.feed.snapshot .. " snapshot flips (riskier) and " ..
                #ns.feed.vendor .. " possible vendor flips from a scan " .. ns.Ago(ns.FeedAge()) .. "."
            if ns.FeedIsOld() then msg = msg .. " That's old: is the sync helper running?" end
            ns.Print(msg)
        else
            ns.Print("No flip data loaded. " .. (ns.dataProblem or "Run the sync helper, then /reload."))
        end
    elseif event == "AUCTION_HOUSE_SHOW" then
        ns.ahOpen = true
        ns.RecordGold()
        if WoWFlipDB.settings.panel and ns.ShowPanel then ns.ShowPanel() end
    elseif event == "AUCTION_HOUSE_CLOSED" then
        ns.ahOpen = false
        ns.RecordGold()
        if ns.HidePanel then ns.HidePanel() end
    elseif event == "GET_ITEM_INFO_RECEIVED" then
        if arg1 and ns.vendorByItem[arg1] then
            ns.GameSellPrice(arg1)
            if ns.RefreshPanel then ns.RefreshPanel() end
        end
    elseif event == "PLAYER_MONEY" then
        if ns.ahOpen then
            ns.RecordGold()
            if ns.RefreshPanel then ns.RefreshPanel() end
        end
    end
end)

SLASH_WOWFLIP1 = "/flip"
SLASH_WOWFLIP2 = "/wowflip"
SlashCmdList["WOWFLIP"] = function(msg)
    msg = strtrim and strtrim(msg or ""):lower() or (msg or ""):lower()
    local s = WoWFlipDB.settings
    if msg == "" or msg == "show" or msg == "toggle" then
        if ns.TogglePanel then ns.TogglePanel() end
    elseif msg == "auto" then
        s.panel = not s.panel
        ns.Print("Open the panel with the Auction House: " .. (s.panel and "on" or "off"))
    elseif msg == "left" or msg == "right" then
        s.side = msg
        if ns.AnchorPanel then ns.AnchorPanel() end
        ns.Print("Panel docks on the " .. msg .. " of the Auction House.")
    elseif msg:match("^length") then
        local h = tonumber(msg:match("(%d+)"))
        if h == 2 or h == 8 or h == 24 then
            s.hours = h
            ns.Print("New listings default to " .. h .. " hours.")
        else
            ns.Print("Usage: /flip length 2 | 8 | 24  (now " .. tostring(s.hours or "the scan's default") .. ")")
        end
    elseif msg == "tooltip" then
        s.tooltip = not s.tooltip
        ns.Print("Tooltip lines: " .. (s.tooltip and "on" or "off"))
    elseif msg == "status" then
        if ns.feed then
            ns.Print("Scan " .. ns.Ago(ns.FeedAge()) .. ", house " .. tostring(ns.feed.house_id) ..
                ", " .. #ns.feed.flips .. " market flips, " .. #ns.feed.snapshot .. " snapshot flips, " ..
                #ns.VendorList() .. " vendor flips (of " .. #ns.feed.vendor .. " checked against game prices), bankroll " ..
                ns.Money(ns.feed.bankroll) .. " (" .. tostring(ns.feed.profile) .. ").")
        else
            ns.Print("No flip data loaded. " .. (ns.dataProblem or ""))
        end
    else
        ns.Print("/flip  show or hide the panel")
        ns.Print("/flip left | right  dock the panel on that side of the AH")
        ns.Print("/flip auto  open the panel with the AH (on/off)")
        ns.Print("/flip tooltip  flip prices on tooltips (on/off)")
        ns.Print("/flip length 2 | 8 | 24  default auction length for List")
        ns.Print("/flip status  when the data was scanned")
    end
end
