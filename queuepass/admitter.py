"""Runs admission in the background. Every app server has one, and they need no leader."""

import asyncio
import contextlib
import logging
import random
from collections.abc import Sequence

from queuepass.room import WaitingRoom

log = logging.getLogger(__name__)


class Admitter:
    def __init__(self, rooms: Sequence[WaitingRoom], interval_s: float) -> None:
        self._rooms = rooms
        self._interval_s = interval_s
        self._wake = asyncio.Event()
        self.admitted = 0  # by this server
        self.most_active = 0  # highest count this server has seen

    def nudge(self) -> None:
        """A slot was just freed: do not wait for the next tick."""
        self._wake.set()

    async def run(self) -> None:
        while True:
            self._wake.clear()
            for room in self._rooms:
                try:
                    await self._fill(room)
                except Exception as error:
                    # The loop must survive anything, or this server would stop admitting for good.
                    # Nobody gets in until it works again, which is the safe direction.
                    log.warning("Could not admit buyers to %s: %r", room.event, error)
            # Jitter keeps the servers from all calling Redis at the same moment.
            pause = self._interval_s * random.uniform(0.7, 1.3)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake.wait(), timeout=pause)

    async def _fill(self, room: WaitingRoom) -> None:
        more = True
        while more:
            result = await room.admit()
            self.admitted += len(result.admitted)
            self.most_active = max(self.most_active, result.active)
            more = result.more
