"""The background loop that lets buyers in."""

import asyncio
import contextlib
from typing import ClassVar

from conftest import Servers
from redis.exceptions import RedisError

from queuepass.admitter import Admitter
from queuepass.room import AdmitResult, WaitingRoom


class Unreliable(WaitingRoom):
    failures: ClassVar[list[Exception]] = [RedisError("down"), ValueError("a bug")]

    async def admit(self) -> AdmitResult:
        if self.failures:
            raise self.failures.pop()
        return await super().admit()


async def test_it_keeps_going_after_errors_and_works_through_a_backlog(servers: Servers) -> None:
    [room] = servers.start(1, batch=10, kind=Unreliable)
    await room.open(35)
    for i in range(50):
        await room.join(f"buyer-{i}")
    admitter = Admitter([room], interval_s=0.01)
    loop = asyncio.create_task(admitter.run())
    async with asyncio.timeout(60):
        while admitter.admitted < 35:
            await asyncio.sleep(0.01)
    assert admitter.most_active == 35
    assert room.failures == []
    loop.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await loop


async def test_a_freed_slot_is_filled_without_waiting_for_the_next_tick(servers: Servers) -> None:
    [room] = servers.start(1)
    await room.open(1)
    admitter = Admitter([room], interval_s=100_000)
    loop = asyncio.create_task(admitter.run())
    async with asyncio.timeout(60):
        while (await room.stats()).admitted == 0:
            await room.join("ann")
            admitter.nudge()
            await asyncio.sleep(0.01)
        await room.join("bob")
        await room.release("ann", 1, "left")
        admitter.nudge()
        while (await room.stats()).admitted == 1:
            await asyncio.sleep(0.01)
    loop.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await loop
