# Design notes

## Problem

Tickets go on sale at 10:00 and thousands of people arrive in the same second. The shop can serve a hundred. A waiting room lets a hundred in, keeps the rest in order, and lets the next person in when somebody is done.

Several app servers share the work, so two mistakes are easy. Two servers count the same free slot and both fill it. Or the order comes from server clocks that disagree. Buyers also vanish without a word, and an empty chair must not hold up the line.

## Approach

All state is in Redis, and each change is one Lua script. Redis runs one script at a time, so a script always sees the result of the one before.

**Never more than N.** Only [`admit.lua`](../queuepass/lua/admit.lua) adds an active buyer. It counts the active buyers and moves in at most N minus that count, with nothing able to run in between. Every other script can only make the count smaller.

**First come, first served.** A place is the next value of a counter in Redis, taken in the same script that puts the buyer in line. Admission always takes the lowest place. A new place is always higher than every earlier one, so the places of admitted buyers can only go up.

**Time.** Scripts read the Redis clock. App servers never compare their own clocks with anything stored.

## Data model

Six keys per event, all starting with `queuepass:{event}:`. The braces keep them on one node of a Redis Cluster.

| Key | Type | Content |
|---|---|---|
| `waiting` | sorted set | Buyer → place |
| `seen` | sorted set | Waiting buyer → last heartbeat |
| `active` | sorted set | Buyer → when the slot ends |
| `unclaimed` | set | Admitted buyers who have not shown up yet |
| `places` | hash | Buyer → place, for everyone waiting or active |
| `meta` | hash | Limit, arrival counter, totals, counts for the estimate |

A buyer who is done is removed from everything but the totals. An old ticket or pass then matches nothing, so no list of used passes is needed.

## One buyer

```mermaid
sequenceDiagram
    participant B as Browser
    participant S as Any app server
    participant R as Redis
    B->>S: POST join (signed browser cookie)
    S->>R: join.lua
    R-->>S: place 1348
    S-->>B: ticket = sign(event, buyer, place)
    loop every 2 to 20 s, with jitter
        B->>S: POST heartbeat (ticket)
        S->>R: heartbeat.lua
        S-->>B: position, estimate, when to ask again
    end
    Note over S,R: Every server runs admit.lua twice a second,<br/>and at once when it frees a slot
    S->>R: admit.lua
    B->>S: POST heartbeat (ticket)
    S->>R: heartbeat.lua: first sign of life, full time starts
    S-->>B: pass = sign(event, buyer, place, slot end)
    B->>S: POST checkout (ticket + pass)
    S->>R: release.lua: one call gets 1, all others 0
    S-->>B: order placed
```

## When things go wrong

| Event | Result |
|---|---|
| Buyer closes the page while waiting | Removed after 90 s without a heartbeat |
| Buyer closes the page just before being let in | The slot is freed after 90 s, because nobody showed up for it |
| Buyer closes the page at checkout | The slot is freed when its time runs out |
| Buyer refreshes, opens a second tab or double-clicks | Same browser cookie, same place |
| App server dies | Nothing to clean up. The other servers keep admitting, and buyers reach them through the load balancer |
| Redis is down or slow | Everyone gets `503`, nobody is let in, and the page keeps trying |
| Redis comes back with its data | The line is intact. `admit.lua` notices that it has not run for a while and gives every waiting buyer the full 90 s again to be heard. Slots at checkout are not extended |
| Redis loses its data | The line is lost and everyone joins again in a new order |
| Redis clock jumps forward / back | Slots end early / late. N still holds, because the script counts buyers, not time |

## Trade-offs

- **Polling instead of server-sent events.** See [ADR 3](adr/0003-heartbeat-is-the-poll.md).
- **A fixed time at checkout.** A heartbeat during checkout would free abandoned slots sooner, but would also throw out buyers who are on their bank's page.
- **Patience against speed.** Browsers slow hidden tabs down to about one timer a minute. The 90 s limits allow for that, at the price of a slot sometimes standing empty for 90 s.
- **Not strictly full.** A freed slot is refilled at once by the server that freed it. If that server dies first, the next tick of another one does it, within about 0.65 s.

## Limits

They are listed in the [README](../README.md#limits).

## At 100 times the traffic

1. **Heartbeats come first.** 500,000 waiting buyers asking every 20 s is 25,000 scripts a second, on one Redis thread. Publish one "now serving" number per second through a CDN instead, and let each page compare it with its own place. Only heartbeats would still reach Redis, and they could be rarer.
2. **Joins** arrive in one spike. Put them on a queue and hand out numbers in batches, as AWS's solution does. The order is then the order of the queue.
3. **Many events** already spread over a Redis Cluster, one node per event.
4. **One huge event** cannot be split without giving up exact order. Cloudflare's design accepts that: it groups arrivals by minute.
