# QueuePass

A virtual waiting room for ticket sales. Thousands of buyers arrive at once, a fixed number may check out at a time, and everyone else keeps their place in line.

[![CI](https://github.com/hamzashafqat123/queuepass/actions/workflows/ci.yml/badge.svg)](https://github.com/hamzashafqat123/queuepass/actions/workflows/ci.yml) [![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

![QueuePass demo page](docs/screenshot.jpg)

*2,000 simulated buyers, one square each, in order of arrival. The coral band is the checkout moving through the line.*

This is a reference implementation, built to study one problem properly. It has not run a real sale.

## What it does

- Gives each buyer a signed ticket with their place. Refreshing the page, opening a second tab or double-clicking keeps the same place.
- Lets at most N buyers check out at a time. When one buys, leaves or runs out of time, the next one is let in.
- Notices buyers who closed the page and removes them, so they do not hold up the line.
- Gives an admitted buyer a signed pass, valid until their time runs out. The checkout route accepts it once, and only together with that buyer's own ticket.
- Shows each buyer their position and a rough waiting time.

**The guarantees:** (1) there are never more than N active buyers, however many app servers let people in at the same moment, and (2) buyers who stay are let in in the order they arrived. Both hold as long as Redis keeps its data. [Limits](#limits) says what happens otherwise.

## Why it's interesting

- **Counting and admitting are one step.** A [Lua script](queuepass/lua/admit.lua) ends overdue slots, counts active buyers and moves the next ones in. Redis lets nothing run in between, so servers need no leader and no lock.
- **Order does not depend on clocks.** A place is the next number from a counter in Redis. Servers whose clocks disagree cannot reorder the line.
- **Buyers who vanish are the normal case.** They may go while waiting, just before their turn, or at checkout. Each case has its own time limit and its own test.
- **An outage does not empty the line.** After a pause, the script knows that nobody could be heard, and gives everyone time to report back.
- **No list of used passes.** A pass names a place in line, and a place exists only while its buyer holds it. After checkout the pass matches nothing.

## Architecture

```mermaid
flowchart LR
    B[Waiting pages] -- "join, heartbeat, checkout" --> LB[Load balancer]
    LB --> A1 & A2 & A3
    subgraph servers[App servers, all alike]
        A1[API + admission loop]
        A2[API + admission loop]
        A3[API + admission loop]
    end
    A1 & A2 & A3 -- Lua scripts --> R[("Redis<br/>line, slots, counter")]
```

| File | Role |
|---|---|
| [`lua/admit.lua`](queuepass/lua/admit.lua) | The core. Start here |
| [`room.py`](queuepass/room.py) | Typed Python access to the five scripts |
| [`admitter.py`](queuepass/admitter.py) | Runs admission twice a second on every server, and at once when a slot is freed |
| [`tokens.py`](queuepass/tokens.py) | Signs and checks tickets and passes (HMAC-SHA256) |
| [`pacing.py`](queuepass/pacing.py) | Waiting time estimate and polling delay |
| [`api.py`](queuepass/api.py) | HTTP routes |
| [`demo/`](queuepass/demo) | The simulated crowd and the page above |

More detail: [design notes](docs/DESIGN.md) and the decision records for [one script](docs/adr/0001-admission-is-one-script.md), [the place counter](docs/adr/0002-place-number-from-redis.md) and [polling](docs/adr/0003-heartbeat-is-the-poll.md).

### How the waiting time is estimated

`position × time ÷ slots that ended in that time`, measured over the last 30 to 60 seconds. If 60 slots ended in 30 seconds, the 100th buyer is told 50 seconds.

It assumes the near future looks like the recent past, so it is often wrong. It is too long when people ahead give up, and too short when the next buyers are slower. It lags for up to a minute after N changes. Until at least 5 slots have ended and 5 seconds have passed, the page says that it does not know yet.

## How I know it works

59 tests. The important ones use several servers at once and a crowd that misbehaves.

| Test | What it shows |
|---|---|
| [A whole sale](tests/test_guarantees.py): 2,000 buyers, 25 slots, 4 servers with 2 admission loops each. A quarter of the buyers may leave, close the page or crash at checkout | Active buyers reach 25 and never 26, counted in Redis and by the buyers themselves. Buyers are let in strictly by place, places follow the real order of arrival, and only buyers who gave up are skipped. Everyone who stays buys exactly once |
| [Three server processes](tests/test_processes.py), 150 buyers over HTTP, 8 slots. One server is killed during the sale | Never more than 8 inside. The sale finishes on the other two, and nobody loses their place |
| Four servers admit without the script (tests only) | 40 buyers in a room for 10. All four count first and then act, so the result does not depend on luck. The same code is correct with one server |
| [Running stack](tests/check_stack.py): 30 buyers, 5 slots, 2 servers. 3 buyers vanish at checkout | Never more than 5 active, and the abandoned slots are used again. CI runs this against the containers |

**Where they ran.** On Windows, against fakeredis, an emulator behind a real TCP port: four full passes, no failures. On Linux (WSL), against a real Redis 6.2.5, where the whole suite passed ten times in a row, and also with the CPU overloaded and with the test process freezing for up to 0.8 seconds at a time. CI runs it against Redis 7.

I also broke the code on purpose and ran the tests:

| Change | What the tests did |
|---|---|
| Count in one call, admit in the next | 4 failed. The sale reached 50 active buyers instead of 25 |
| Order slightly off, as with clocks that disagree | The whole sale failed |
| Let in silent buyers at the front | 1 failed |
| Never remove silent buyers | 3 failed |
| Never free overdue slots | 1 failed (I left the whole sale out, because it would never end) |
| Give a new place on every join | 4 failed |
| Accept a ticket from an earlier visit | 1 failed |
| Do not check the time when a pass is used | 2 failed |
| Extend the slot on every heartbeat | 1 failed. The first version of that test missed it, so I rewrote the test |
| Treat an outage as silence | 1 failed |
| Do not compare pass and ticket | 1 failed |
| Do not check signatures | 5 failed |
| Accept a ticket as a pass | 2 failed |

## Benchmark

`python bench/load.py redis://...` with 5,000 buyers in line, on an 8-thread Windows laptop with 8 GB RAM. Redis 6.2.5 and the script both ran in WSL on that laptop, with other work going on, so this measures one busy Python client more than it measures Redis.

| Call | Callers | Per second | p50 | p99 |
|---|---|---|---|---|
| Join | 32 | 3,243 | 8.68 ms | 16.61 ms |
| Heartbeat | 1 | 1,050 | 0.88 ms | 2.34 ms |
| Heartbeat | 32 | 1,868 | 10.18 ms | 74.19 ms |
| Admit, room is full | 1 | 1,116 | 0.88 ms | 1.35 ms |
| Raise the limit and admit 100 | 1 | 157 | 6.43 ms | 9.46 ms |

The last row is two calls. Without an address, the script uses the emulator. CI prints the same table for Redis 7.

## Tech stack

Python 3.12, FastAPI, asyncio, Redis 7 with Lua, redis-py, pytest, mypy (strict), Ruff, Docker, GitHub Actions. fakeredis stands in for Redis in the local demo and local tests.

## API overview

| Method | Path | Purpose |
|---|---|---|
| GET | `/events/{event}` | The waiting page |
| POST | `/events/{event}/join` | Take a place, or get the one this browser already has |
| POST | `/events/{event}/heartbeat` | "Still here". Returns position and estimate, or the checkout pass |
| DELETE | `/events/{event}/place` | Leave |
| GET | `/events/{event}/checkout` | Protected. Stands for the shop's pages. Does not use up the pass |
| POST | `/events/{event}/checkout` | Protected. Buys, uses up the pass and frees the slot |
| GET | `/events/{event}/stats` | Counts |
| GET | `/health` | 503 if Redis does not answer |

The ticket goes in the `X-Queue-Ticket` header and the pass in `X-Queue-Pass`. Errors are problem+json. Swagger UI is at `/docs`.

## Run locally

Needs only Python 3.12. No Redis, no Docker.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[dev]" -c constraints.txt
.venv\Scripts\python -m queuepass
```

Open http://localhost:8105, press **Open the sale**, and move the slider. **Close every page** makes all simulated buyers vanish without a word. **Join the line yourself** opens a real waiting page behind the crowd.

On Linux or macOS, use `.venv/bin/python` instead.

## Run tests

```powershell
.venv\Scripts\python -m pytest
```

This uses the emulator and takes one to six minutes, depending on how busy the laptop is. For a real Redis, set `QUEUEPASS_TEST_REDIS` first, for example to `redis://localhost:6379/0`. CI runs both.

## Run with Docker

```powershell
docker compose up --build
```

This starts Redis 7 and two app containers that share one line, at http://localhost:8105 and http://localhost:8106. To send buyers through both, run `python tests/check_stack.py concert http://127.0.0.1:8105 http://127.0.0.1:8106` once after a fresh start. Each page draws only the crowd it started itself. The three large numbers cover both.

For real settings, see [.env.example](.env.example). To change N during a sale, set it in Redis: `HSET queuepass:{concert}:meta limit 150`.

## Limits

- **If Redis loses its data, the line is gone** and buyers join again in a new order. A failover to a replica that was slightly behind loses the latest changes, which could admit a buyer twice or reuse a slot. Use `appendonly yes` and `noeviction`.
- **One place per browser, not per person.** Someone with several browsers, or a script, gets several places. Stopping that needs a login or a bot check in front.
- **A pass cannot be used without its ticket, but a buyer can give away both.** That hands over their own turn. It still counts as one slot and one checkout.
- **Lowering N removes nobody.** The room shrinks to the new limit as buyers finish.
- **Checkout here is a placeholder.** A real shop has to take payment inside the slot. It should reserve the seats and collect the money before it uses up the pass, and decide what happens if time runs out in between.
- **An answer can get lost.** If the server dies right after a checkout, the buyer sees an error although the order went through. A real shop would look the order up by place number.
- **Every waiting buyer costs Redis a small script every 2 to 24 seconds.** The [design notes](docs/DESIGN.md#at-100-times-the-traffic) say what to change for much larger crowds.

## Prior art

- [PrestoPass](https://github.com/Abhishek-k03/PrestoPass), a complete ticket shop with a waiting room in Redis. I read its README and queue code as a checklist. It showed me what else frees a slot (failed payment, disconnect) and that repeated polls must not queue a buyer twice. It solves a wider problem, with seat maps, payments and accounts. QueuePass does only the queue and differs there: it counts and admits in one script instead of separate commands, orders by a counter instead of a join timestamp, gives slots a time limit, and keeps the line when an app server restarts.
- [Cloudflare: Building Waiting Room on Workers and Durable Objects](https://blog.cloudflare.com/building-waiting-room-on-workers-and-durable-objects/). It runs in many data centres, so it accepts going slightly over the limit for a moment and keeps order by minute of arrival. QueuePass makes the opposite trade: exact, but tied to one Redis. The estimate from the recent rate of admission is also theirs.
- [AWS: Introducing AWS Virtual Waiting Room](https://aws.amazon.com/blogs/compute/introducing-aws-virtual-waiting-room/). Buyers trade a number and a device ID for a signed token with a time limit. Tying the pass to the browser comes from there. The article's batching of joins through a queue is what I would add for a larger scale.

No code was copied from any of these.

## Project structure

```
queuepass/        the app
  lua/            the scripts that run inside Redis
  demo/           simulated crowd
  static/         demo page and waiting page
tests/            see "How I know it works"
bench/            load.py
docs/             DESIGN.md, adr/
```

## What I'd add next

- A "now serving" number served from a CDN, so most waiting pages never reach the app.
- A pre-sale lobby that shuffles everyone who came early, so the opening second is not a race.
- Metrics for the age of the line, the share of no-shows and the length of each admission run.

Hamza Shafqat · https://hamza-shafqat.pages.dev
