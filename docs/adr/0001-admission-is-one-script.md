# 1. Admission is one Lua script

**Status:** accepted

## Context

To let buyers in, a server must end overdue slots, count who is active and move the next ones over. If two servers count at the same time, both see the same free slots, and the room overfills.

## Decision

One Lua script does all three steps. Every server runs it twice a second, and right after it frees a slot. There is no leader. Each run handles at most 500 waiting buyers, so Redis is not blocked for long, and says whether there is more to do.

## Alternatives

- **A lock around separate commands.** Works until the holder pauses for longer than the lock lasts. Then two servers are inside, and preventing that needs a fencing check in Redis anyway.
- **One elected admitter.** Same problem during a change of leader, plus the election itself.
- **`WATCH` and `MULTI`.** Correct, but with many servers competing for one key, most attempts fail and start again.
- **Redis Functions.** Same guarantee, but needs Redis 7 and a deployment step for the library.

## Consequences

- More servers mean more wasted calls, but never extra admissions.
- The most important logic is in Lua, away from the type checker. It is kept short and tested against a real server.
- On Redis Cluster an event lives on one node, because a script can only touch one.
