-- Ends a buyer's visit. Returns 1 for the one call that ended it, 0 for every other.
-- ARGV: buyer, place, reason ('finished' needs a live, claimed slot; 'left' works from anywhere)
local buyer, place, reason = ARGV[1], ARGV[2], ARGV[3]
if not holds_place(buyer, place) then return 0 end

if slot_end(buyer) then
    if reason == 'finished' and redis.call('SISMEMBER', UNCLAIMED, buyer) == 1 then return 0 end
    end_slot(buyer, reason)
    return 1
end
if reason == 'left' and redis.call('ZSCORE', WAITING, buyer) then
    remove_waiting(buyer, reason)
    return 1
end
return 0
