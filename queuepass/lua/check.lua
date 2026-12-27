-- Milliseconds left in the buyer's slot, or 0 if they do not hold one. Changes nothing.
-- ARGV: buyer, place
if not holds_place(ARGV[1], ARGV[2]) then return 0 end
local ends = slot_end(ARGV[1])
if not ends or redis.call('SISMEMBER', UNCLAIMED, ARGV[1]) == 1 then return 0 end
return ends - now
