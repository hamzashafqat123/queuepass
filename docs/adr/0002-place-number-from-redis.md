# 2. Order comes from a counter, not a timestamp

**Status:** accepted

## Context

The line needs an order that every server agrees on. The usual choice is a sorted set scored by the time the buyer joined.

## Decision

`join.lua` increments a counter in Redis and uses the result as the score. The same script puts the buyer in line. A buyer who already holds a place gets that one back.

## Alternatives

- **The app server's clock.** Clocks differ by milliseconds or more. A buyer who reaches a server with a slow clock jumps ahead of thousands during the opening rush.
- **The Redis clock.** One clock, but two buyers can get the same microsecond, and a clock can be set back.
- **A random order for everyone who came before opening time**, as some ticket sellers do. It is arguably fairer, since a fast connection stops being an advantage. It is a different promise, though, and could be added as a step before this one.

## Consequences

- Order means the order in which Redis received the joins, not the order of clicks. Network delay before that cannot be seen.
- Places are never reused, so the number on a ticket also tells one visit from the next. An old pass cannot be used on a new visit.
- If Redis loses the counter, places start at 1 again. Tickets from before match no stored place and are refused.
