-- "I am still here." Also tells the buyer where they stand.
-- ARGV: buyer, place, slot_ms
local buyer, place, slot_ms = ARGV[1], ARGV[2], tonumber(ARGV[3])
if not holds_place(buyer, place) then return {'gone'} end

local rank = redis.call('ZRANK', WAITING, buyer)
if rank then
    redis.call('ZADD', SEEN, now, buyer)
    local m = redis.call('HMGET', META, 'limit', 'window', 'window_ended', 'window_before', 'first_admission')
    local window = math.floor(now / TURNOVER_WINDOW_MS)
    local ended = 0
    if tonumber(m[2] or -1) == window then
        ended = tonumber(m[3]) + tonumber(m[4])
    elseif tonumber(m[2] or -1) == window - 1 then
        ended = tonumber(m[3])
    end
    -- The counts cover the previous window and this one so far, or less if the sale is younger.
    local measured = math.min(now - tonumber(m[5] or now), TURNOVER_WINDOW_MS + now % TURNOVER_WINDOW_MS)
    return {'waiting', rank + 1, tonumber(m[1]), ended, measured}
end

local ends = slot_end(buyer)
if not ends then return {'gone'} end
if redis.call('SREM', UNCLAIMED, buyer) == 1 then
    -- First sign of life since being let in: the full time starts now. Never extended again.
    ends = now + slot_ms
    redis.call('ZADD', ACTIVE, ends, buyer)
end
return {'active', ends, ends - now}
