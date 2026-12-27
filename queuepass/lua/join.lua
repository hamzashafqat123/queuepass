-- Gives a buyer the next place, or the one they already hold. Returns {place, is_new}.
-- ARGV: buyer
local buyer = ARGV[1]
if redis.call('HEXISTS', META, 'limit') == 0 then return false end

local place = redis.call('HGET', PLACES, buyer)
if place then
    if redis.call('ZSCORE', WAITING, buyer) then
        redis.call('ZADD', SEEN, now, buyer)
        return {place, 0}
    end
    if slot_end(buyer) then return {place, 0} end
    end_slot(buyer, 'expired')
end

place = redis.call('HINCRBY', META, 'arrivals', 1)
redis.call('ZADD', WAITING, place, buyer)
redis.call('ZADD', SEEN, now, buyer)
redis.call('HSET', PLACES, buyer, place)
return {place, 1}
