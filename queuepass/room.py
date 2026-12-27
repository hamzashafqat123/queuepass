"""The waiting room. Every change is one Lua script, so any number of app servers can share it."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from redis.asyncio import Redis

_LUA = Path(__file__).parent / "lua"


class UnknownEvent(Exception):
    """No room has been opened for this event."""


@dataclass(frozen=True)
class Timing:
    heartbeat_ms: int  # a waiting buyer who is silent for this long has left
    claim_ms: int  # time an admitted buyer has to show up
    slot_ms: int  # time to check out, counted from showing up


@dataclass(frozen=True)
class Waiting:
    position: int  # 1 is next
    limit: int
    slots_ended: int  # recently, over the last `measured_ms`
    measured_ms: int


@dataclass(frozen=True)
class Active:
    ends_at_ms: int  # Redis clock
    left_ms: int


@dataclass(frozen=True)
class Gone:
    """The place was used, given up, or lost through silence or running out of time."""


@dataclass(frozen=True)
class Admitted:
    buyer: str
    place: int
    number: int  # 1 for the first buyer ever let in, and so on without gaps


@dataclass(frozen=True)
class AdmitResult:
    active: int
    limit: int
    more: bool  # stopped at the batch size; run again
    admitted: list[Admitted]


@dataclass(frozen=True)
class Stats:
    limit: int
    waiting: int
    active: int
    arrivals: int
    admitted: int
    finished: int
    left: int
    dropped: int  # waiting, went silent
    no_show: int  # admitted, never showed up
    expired: int  # ran out of time in the slot


class WaitingRoom:
    def __init__(self, redis: Redis, event: str, timing: Timing, batch: int = 500) -> None:
        self.event = event
        self._redis = redis
        self._timing = timing
        self._batch = batch
        # The braces keep one event's keys on one Redis Cluster node, which a script needs.
        names = ("meta", "waiting", "seen", "active", "unclaimed", "places")
        self.keys = [f"queuepass:{{{event}}}:{name}" for name in names]
        self._meta, self._waiting, _, self._active, *_ = self.keys
        common = (_LUA / "common.lua").read_text(encoding="utf-8")
        self._scripts = {
            name: redis.register_script(common + (_LUA / f"{name}.lua").read_text(encoding="utf-8"))
            for name in ("admit", "join", "heartbeat", "check", "release")
        }

    async def _run(self, script: str, *args: str | int) -> Any:
        return await self._scripts[script](keys=self.keys, args=list(args))

    async def open(self, limit: int) -> None:
        """Create the room. If it already exists, its limit is kept."""
        await self._redis.hsetnx(self._meta, "limit", str(limit))

    async def set_limit(self, limit: int) -> None:
        """Lowering it removes nobody: the room shrinks as buyers finish."""
        await self._redis.hset(self._meta, "limit", str(limit))

    async def join(self, buyer: str) -> tuple[int, bool]:
        """Return the buyer's place and whether it is new."""
        reply = await self._run("join", buyer)
        if reply is None:
            raise UnknownEvent(self.event)
        return int(reply[0]), bool(int(reply[1]))

    async def heartbeat(self, buyer: str, place: int) -> Waiting | Active | Gone:
        state, *values = await self._run("heartbeat", buyer, place, self._timing.slot_ms)
        numbers = [int(value) for value in values]
        if state == "waiting":
            return Waiting(*numbers)
        if state == "active":
            return Active(*numbers)
        return Gone()

    async def time_left_ms(self, buyer: str, place: int) -> int:
        """0 unless the buyer holds a slot right now."""
        return int(await self._run("check", buyer, place))

    async def release(self, buyer: str, place: int, reason: Literal["finished", "left"]) -> bool:
        """True for exactly one call per visit, however many are made at once."""
        return bool(int(await self._run("release", buyer, place, reason)))

    async def admit(self) -> AdmitResult:
        """Let the next buyers in. Safe to call from anywhere, at any time, as often as you like."""
        t = self._timing
        reply = await self._run("admit", t.heartbeat_ms, t.claim_ms, self._batch)
        if reply is None:
            raise UnknownEvent(self.event)
        active, limit, more, flat = reply
        admitted = [
            Admitted(flat[i], int(flat[i + 1]), int(flat[i + 2])) for i in range(0, len(flat), 3)
        ]
        return AdmitResult(int(active), int(limit), bool(int(more)), admitted)

    async def stats(self) -> Stats:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.hgetall(self._meta)
            pipe.zcard(self._waiting)
            pipe.zcard(self._active)
            meta, waiting, active = await pipe.execute()
        if "limit" not in meta:
            raise UnknownEvent(self.event)
        totals = ("arrivals", "admitted", "finished", "left", "dropped", "no_show", "expired")
        return Stats(
            limit=int(meta["limit"]),
            waiting=waiting,
            active=active,
            **{name: int(meta.get(name, 0)) for name in totals},
        )
