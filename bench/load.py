"""Time each script with 5,000 buyers in line.

python bench/load.py                          the fakeredis emulator
python bench/load.py redis://localhost:6379   a real Redis
"""

import asyncio
import sys
import time
import uuid
from collections.abc import Awaitable, Callable

from queuepass.connections import EmbeddedRedis, connect
from queuepass.room import Timing, WaitingRoom

BUYERS = 5_000
HOUR_MS = 3_600_000


async def measure(name: str, calls: int, callers: int, call: Callable[[int], Awaitable[object]]):
    times: list[float] = []
    numbers = iter(range(calls))

    async def caller() -> None:
        for number in numbers:
            start = time.perf_counter()
            await call(number)
            times.append((time.perf_counter() - start) * 1000)

    start = time.perf_counter()
    await asyncio.gather(*(caller() for _ in range(callers)))
    rate = calls / (time.perf_counter() - start)
    times.sort()
    p50, p99 = times[len(times) // 2], times[int(len(times) * 0.99)]
    print(f"| {name} | {callers} | {rate:,.0f} | {p50:.2f} ms | {p99:.2f} ms |")


async def main(url: str, name: str) -> None:
    redis = connect(url, connections=32, timeout_s=30)
    room = WaitingRoom(redis, f"bench-{uuid.uuid4().hex[:8]}", Timing(HOUR_MS, HOUR_MS, HOUR_MS))
    print(f"Server: {name} {(await redis.info('server'))['redis_version']}\n")
    print("| Call | Callers | Per second | p50 | p99 |\n|---|---|---|---|---|")
    try:
        await room.open(100)
        await measure("Join", BUYERS, 32, lambda n: room.join(f"buyer-{n}"))
        await measure("Heartbeat", 2_000, 1, lambda n: room.heartbeat(f"buyer-{n}", n + 1))
        await measure("Heartbeat", BUYERS, 32, lambda n: room.heartbeat(f"buyer-{n}", n + 1))
        await room.admit()
        await measure("Admit, room is full", 1_000, 1, lambda n: room.admit())

        async def let_in_100_more(n: int) -> None:
            await room.set_limit(100 * (n + 2))
            assert len((await room.admit()).admitted) == 100

        await measure("Raise the limit and admit 100", 40, 1, let_in_100_more)
    finally:
        await redis.delete(*room.keys)
        await redis.aclose()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        asyncio.run(main(sys.argv[1], "Redis"))
    else:
        embedded = EmbeddedRedis()
        asyncio.run(main(embedded.url, "fakeredis emulating"))
        embedded.close()
