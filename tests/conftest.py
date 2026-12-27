"""Tests use the Redis in QUEUEPASS_TEST_REDIS, or the fakeredis emulator if it is not set."""

import os
import uuid
from collections.abc import AsyncIterator, Callable, Iterator

import pytest
from redis.asyncio import Redis

from queuepass.connections import EmbeddedRedis, connect
from queuepass.room import Timing, WaitingRoom

# Long enough that no slow machine ever times a buyer out by accident.
PATIENT = Timing(heartbeat_ms=3_600_000, claim_ms=3_600_000, slot_ms=3_600_000)


def pytest_report_header() -> str:
    url = os.environ.get("QUEUEPASS_TEST_REDIS")
    return f"redis: {'real server at ' + url if url else 'fakeredis emulator over TCP'}"


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    if url := os.environ.get("QUEUEPASS_TEST_REDIS"):
        yield url
        return
    embedded = EmbeddedRedis()
    yield embedded.url
    embedded.close()


@pytest.fixture
def event() -> str:
    return f"test-{uuid.uuid4().hex[:12]}"


@pytest.fixture
async def redis(redis_url: str, event: str) -> AsyncIterator[Redis]:
    """A separate connection for looking at, and changing, what the servers stored."""
    client = connect(redis_url, connections=4, timeout_s=60)
    yield client
    await client.delete(*WaitingRoom(client, event, PATIENT).keys)
    await client.aclose()


class Servers:
    """App servers sharing one room. Each has its own connections, as separate processes would."""

    def __init__(self, url: str, event: str) -> None:
        self._url, self._event, self._clients = url, event, list[Redis]()

    def start[R: WaitingRoom](
        self,
        count: int,
        timing: Timing = PATIENT,
        batch: int = 500,
        kind: Callable[..., R] = WaitingRoom,  # type: ignore[assignment]
    ) -> list[R]:
        clients = [connect(self._url, connections=6, timeout_s=60) for _ in range(count)]
        self._clients += clients
        return [kind(client, self._event, timing, batch) for client in clients]

    async def stop(self) -> None:
        for client in self._clients:
            await client.aclose()


@pytest.fixture
async def servers(redis_url: str, event: str, redis: Redis) -> AsyncIterator[Servers]:
    group = Servers(redis_url, event)
    yield group
    await group.stop()


class Clockwork:
    """Makes time pass for one buyer by moving what is stored, so no test has to sleep."""

    def __init__(self, redis: Redis, event: str) -> None:
        self._redis = redis
        self._keys = dict(
            zip(
                ("meta", "waiting", "seen", "active", "unclaimed", "places"),
                WaitingRoom(redis, event, PATIENT).keys,
                strict=True,
            )
        )

    async def goes_silent(self, *buyers: str) -> None:
        await self._redis.zadd(self._keys["seen"], dict.fromkeys(buyers, 1), xx=True)

    async def runs_out_of_time(self, *buyers: str) -> None:
        await self._redis.zadd(self._keys["active"], dict.fromkeys(buyers, 1), xx=True)

    async def outage(self, *buyers: str) -> None:
        """Nobody was heard and nobody was admitted for a very long time."""
        await self.goes_silent(*buyers)
        await self._redis.hset(self._keys["meta"], "last_run", 1)

    async def forget_the_last_run(self) -> None:
        """So that a stall of the test machine does not look like an outage."""
        await self._redis.hdel(self._keys["meta"], "last_run")

    async def patience_ends(self) -> None:
        await self._redis.hset(self._keys["meta"], "patient_until", 1)

    async def slot_ends_at(self, buyer: str, at_ms: int) -> None:
        await self._redis.zadd(self._keys["active"], {buyer: at_ms}, xx=True)

    async def holds_place(self, buyer: str) -> bool:
        return bool(await self._redis.hexists(self._keys["places"], buyer))

    async def active(self) -> int:
        return int(await self._redis.zcard(self._keys["active"]))

    async def next_window(self) -> None:
        """The turnover counts now belong to the window before this one."""
        await self._redis.hincrby(self._keys["meta"], "window", -1)


@pytest.fixture
def clockwork(redis: Redis, event: str) -> Clockwork:
    return Clockwork(redis, event)
