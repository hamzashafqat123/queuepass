# 3. The page polls, and the poll is the heartbeat

**Status:** accepted

## Context

The page needs to know its position, and the server needs to know that the page is still open. The candidates are server-sent events and polling.

## Decision

The page sends one request that does both. The answer says when to ask again: every 2 seconds near the front, up to 20 seconds at the back, plus or minus 20% at random. After 90 seconds of silence a buyer is out. The app refuses to start if two of the slowest polls do not fit in that time.

## Alternatives

- **Server-sent events.** Faster news and fewer requests, but one open connection per buyer on every server, and a rush of reconnects when a server dies. An open connection also proves little: a phone that lost its network can look connected for minutes. A heartbeat would still be needed.
- **A "leaving" message when the page closes.** Browsers send the same event for a refresh, which would cost people their place. The Leave button does it explicitly.

## Consequences

- A buyer at the front can wait about 2.4 seconds to hear the good news. One who moves up quickly from far back can wait up to 24. This time is not taken from the checkout time, which starts with the first request after being let in.
- Any server can answer any request, so servers need no sticky sessions.
- Load grows with the number of waiting buyers. See [the design notes](../DESIGN.md#at-100-times-the-traffic).
