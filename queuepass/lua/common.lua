-- Put in front of every other script. One room is six keys:
--   meta       hash    limit, arrival counter, totals, turnover counts
--   waiting    zset    buyer -> place in line (from the arrival counter)
--   seen       zset    waiting buyer -> time of last heartbeat, ms
--   active     zset    buyer -> time the slot ends, ms
--   unclaimed  set     active buyers who have not shown up for their slot yet
--   places     hash    buyer -> place, for everyone waiting or active
local META, WAITING, SEEN, ACTIVE, UNCLAIMED, PLACES =
    KEYS[1], KEYS[2], KEYS[3], KEYS[4], KEYS[5], KEYS[6]

-- The Redis clock is the only clock, so app servers never have to agree on the time.
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000 + math.floor(tonumber(clock[2]) / 1000)

local TURNOVER_WINDOW_MS = 30000

-- Counts ended slots in the current and the previous window. The wait estimate uses them.
local function count_turnover()
    local window = math.floor(now / TURNOVER_WINDOW_MS)
    local current = tonumber(redis.call('HGET', META, 'window') or -1)
    if window ~= current then
        local previous = 0
        if window == current + 1 then
            previous = redis.call('HGET', META, 'window_ended') or 0
        end
        redis.call('HSET', META, 'window', window, 'window_ended', 0, 'window_before', previous)
    end
    redis.call('HINCRBY', META, 'window_ended', 1)
end

local function remove_waiting(buyer, reason)
    redis.call('ZREM', WAITING, buyer)
    redis.call('ZREM', SEEN, buyer)
    redis.call('HDEL', PLACES, buyer)
    redis.call('HINCRBY', META, reason, 1)
end

local function end_slot(buyer, reason)
    redis.call('ZREM', ACTIVE, buyer)
    if redis.call('SREM', UNCLAIMED, buyer) == 1 and reason == 'expired' then
        reason = 'no_show'
    end
    redis.call('HDEL', PLACES, buyer)
    redis.call('HINCRBY', META, reason, 1)
    count_turnover()
end

local function holds_place(buyer, place)
    return redis.call('HGET', PLACES, buyer) == place
end

-- A slot is over the moment its time is up, even if no script has cleared it away yet.
local function slot_end(buyer)
    local ends = tonumber(redis.call('ZSCORE', ACTIVE, buyer) or 0)
    if ends > now then return ends end
    return nil
end

