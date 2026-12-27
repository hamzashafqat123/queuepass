"""Admission without the script. For the tests only, to show what the script prevents."""

import asyncio
from typing import Any

from queuepass.room import WaitingRoom


class NaiveRoom(WaitingRoom):
    """The same steps as admit.lua, but as separate commands from the app server."""

    # Holds every server at the worst moment. Without it the result would depend on luck.
    everyone_has_counted: asyncio.Barrier | None = None

    async def admit_naively(self) -> list[Any]:
        limit = int(await self._redis.hget(self._meta, "limit") or 0)
        free = limit - await self._redis.zcard(self._active)
        if self.everyone_has_counted:
            await self.everyone_has_counted.wait()
        if free <= 0:
            return []
        buyers = [buyer for buyer, _ in await self._redis.zpopmin(self._waiting, free)]
        if buyers:
            await self._redis.zadd(self._active, dict.fromkeys(buyers, 9_999_999_999_999))
        return buyers
