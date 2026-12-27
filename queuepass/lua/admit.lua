-- The heart of QueuePass. Ends overdue slots, counts who is left, and lets in the next buyers.
-- Redis runs a script alone, so no other app server can act between the count and the move.
--
-- ARGV: heartbeat_ms  a waiting buyer silent for this long has left
--       claim_ms      how long an admitted buyer has to show up
--       batch         most waiting buyers to handle per run, so Redis is never held for long
local heartbeat_ms, claim_ms, batch = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])

local limit = tonumber(redis.call('HGET', META, 'limit') or -1)
if limit < 0 then return false end

-- 1. Free the slots whose time is up.
for _, buyer in ipairs(redis.call('ZRANGEBYSCORE', ACTIVE, '-inf', now)) do
    end_slot(buyer, 'expired')
end

-- 2. Remove waiting buyers who went silent, wherever they stand, so positions stay true.
-- If admission itself stood still, there was an outage and nobody could be heard. Then everyone
-- gets the full heartbeat time again, or a short outage would empty the whole line.
local last_run = tonumber(redis.call('HGET', META, 'last_run') or now)
redis.call('HSET', META, 'last_run', now)
if now - last_run > heartbeat_ms / 10 then
    redis.call('HSET', META, 'patient_until', now + heartbeat_ms)
end
local silent_since = now - heartbeat_ms
if now < tonumber(redis.call('HGET', META, 'patient_until') or 0) then silent_since = 0 end
local silent = redis.call('ZRANGEBYSCORE', SEEN, '-inf', silent_since, 'LIMIT', 0, batch)
for _, buyer in ipairs(silent) do
    remove_waiting(buyer, 'dropped')
end

-- 3. Fill the free slots from the front of the line.
local free = limit - redis.call('ZCARD', ACTIVE)
local handled = 0
local admitted = {}
while free > 0 and handled < batch do
    local head = redis.call('ZPOPMIN', WAITING)
    local buyer, place = head[1], head[2]
    if not buyer then break end
    handled = handled + 1
    -- Step 2 stops at one batch, so a silent buyer can still be standing at the front.
    if tonumber(redis.call('ZSCORE', SEEN, buyer) or 0) <= silent_since then
        remove_waiting(buyer, 'dropped')
    else
        redis.call('ZREM', SEEN, buyer)
        redis.call('ZADD', ACTIVE, now + claim_ms, buyer)
        redis.call('SADD', UNCLAIMED, buyer)
        redis.call('HSETNX', META, 'first_admission', now)
        admitted[#admitted + 1] = buyer
        admitted[#admitted + 1] = place
        admitted[#admitted + 1] = redis.call('HINCRBY', META, 'admitted', 1)
        free = free - 1
    end
end

local more = (#silent == batch or handled == batch) and 1 or 0
return {redis.call('ZCARD', ACTIVE), limit, more, admitted}
