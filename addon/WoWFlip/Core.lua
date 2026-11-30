-- WoWFlip: loads the flip feed, records gold for the bankroll, handles events.
local ADDON, ns = ...

ns.flipsByItem, ns.vendorByItem, ns.snapshotByItem, ns.holdByItem = {}, {}, {}, {}
ns.feed = nil

local OLD_AFTER = 90 * 60 -- a scan older than this is flagged as stale

local function Now()
    return (GetServerTime and GetServerTime()) or time()
end
ns.Now = Now

-- Index the feed written by the sync helper (WoWFlipData addon).
function ns.LoadFeed()
    local feed = WoWFlipData_Feed
    ns.flipsByItem, ns.vendorByItem, ns.snapshotByItem, ns.holdByItem = {}, {}, {}, {}
    if type(feed) ~= "table" or feed.version ~= 1 then
        ns.feed = nil
        return
    end
    ns.feed = feed
    feed.flips = feed.flips or {}
    feed.vendor = feed.vendor or {}
    feed.prices = feed.prices or {}
    feed.snapshot = feed.snapshot or {} -- riskier flips from current listings only
    feed.hold = feed.hold or {} -- reagents to buy and hold until they recover
    for _, f in ipairs(feed.flips) do ns.flipsByItem[f.item_id] = f end
    for _, v in ipairs(feed.vendor) do ns.vendorByItem[v.item_id] = v end
    for _, f in ipairs(feed.snapshot) do ns.snapshotByItem[f.item_id] = f end
    for _, f in ipairs(feed.hold) do ns.holdByItem[f.item_id] = f end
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
    local s = db.settings
    if s.panel == nil then s.panel = true end -- show the panel with the AH
    if s.tooltip == nil then s.tooltip = true end
    if s.side ~= "left" then s.side = "right" end
    if s.tab ~= "vendor" and s.tab ~= "snapshot" and s.tab ~= "hold" and s.tab ~= "sell" then s.tab = "market" end
    if s.hours ~= 2 and s.hours ~= 8 and s.hours ~= 24 then s.hours = nil end -- listing length
end

local events = CreateFrame("Frame")
events:RegisterEvent("ADDON_LOADED")
events:RegisterEvent("PLAYER_LOGIN")
events:RegisterEvent("AUCTION_HOUSE_SHOW")
events:RegisterEvent("AUCTION_HOUSE_CLOSED")
events:RegisterEvent("PLAYER_MONEY")
events:SetScript("OnEvent", function(_, event, arg1)
    if event == "ADDON_LOADED" and arg1 == ADDON then
        InitDB()
        ns.EnsureData()
        ns.LoadFeed()
    elseif event == "PLAYER_LOGIN" then
        ns.RecordGold()
        if ns.feed then
            local msg = #ns.feed.flips .. " market flips, " .. #ns.feed.snapshot .. " snapshot flips (riskier), " ..
                #ns.feed.vendor .. " vendor flips and " .. #ns.feed.hold .. " reagents to hold from a scan " ..
                ns.Ago(ns.FeedAge()) .. "."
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
                #ns.feed.vendor .. " vendor flips, " .. #ns.feed.hold .. " reagents to hold, bankroll " ..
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
