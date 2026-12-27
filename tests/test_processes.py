"""Three real server processes, real HTTP, and one of them is killed in the middle of the sale."""

import asyncio
import os
import random
import re
import subprocess
import sys
from collections.abc import AsyncIterator
from http.cookiejar import DefaultCookiePolicy
from pathlib import Path

import httpx
import pytest
from conftest import Clockwork

from queuepass.room import Stats

BUYERS, LIMIT = 150, 8


class NoCookies(DefaultCookiePolicy):
    def set_ok(self, cookie: object, request: object) -> bool:
        return False


class Server:
    def __init__(self, log: Path, environment: dict[str, str]) -> None:
        self._log = log
        with log.open("wb") as output:
            self.process = subprocess.Popen(
                [
                    *(sys.executable, "-m", "uvicorn", "--factory", "queuepass.api:create_app"),
                    *("--host", "127.0.0.1", "--port", "0"),
                ],
                env={**os.environ, **environment},
                stdout=output,
                stderr=subprocess.STDOUT,
            )

    async def url(self) -> str:
        """The system picks a free port. Uvicorn logs it once it accepts connections."""
        async with asyncio.timeout(120):
            while True:
                text = self._log.read_text(encoding="utf-8", errors="replace")
                if found := re.search(r"running on (http://127\.0\.0\.1:\d+)", text):
                    return found[1]
                assert self.process.poll() is None, text
                await asyncio.sleep(0.1)

    def kill(self) -> None:
        self.process.kill()  # SIGKILL on Linux, TerminateProcess on Windows: no goodbye
        self.process.wait()


@pytest.fixture
async def processes(redis_url: str, event: str, tmp_path: Path) -> AsyncIterator[list[Server]]:
    environment = {
        "QUEUEPASS_EVENTS": f"{event}={LIMIT}",
        "QUEUEPASS_REDIS_URL": redis_url,
        "QUEUEPASS_SECRETS": "test-secret-" * 4,
        "QUEUEPASS_SECURE_COOKIES": "0",
        "QUEUEPASS_HEARTBEAT_SECONDS": "3600",
        "QUEUEPASS_CLAIM_SECONDS": "3600",
        "QUEUEPASS_SLOT_SECONDS": "3600",
        "QUEUEPASS_ADMIT_INTERVAL_SECONDS": "0.05",
        "QUEUEPASS_REDIS_TIMEOUT_SECONDS": "60",
    }
    started = [Server(tmp_path / f"server-{i}.log", environment) for i in range(3)]
    yield started
    for server in started:
        server.kill()


async def test_a_sale_survives_the_death_of_a_server(
    processes: list[Server], event: str, clockwork: Clockwork
) -> None:
    urls = [f"{await server.url()}/events/{event}" for server in processes]
    alive = list(urls)
    inside: set[int] = set()
    most_inside, orders, sampled = 0, list[int](), list[int]()
    dice = random.Random(3)

    async with httpx.AsyncClient(timeout=60) as http:

        async def call(method: str, path: str, headers: dict[str, str]) -> httpx.Response:
            """Any server. If it has died, ask another, as a load balancer would."""
            while True:
                url = dice.choice(alive)
                try:
                    return await http.request(method, f"{url}/{path}", headers=headers)
                except httpx.TransportError:
                    if url == urls[0]:
                        await asyncio.sleep(0.05)
                        continue
                    raise

        async def buyer() -> None:
            nonlocal most_inside
            reply = (await call("POST", "join", {})).raise_for_status()
            headers, place = {"X-Queue-Ticket": reply.json()["ticket"]}, reply.json()["place"]
            while True:
                status = (await call("POST", "heartbeat", headers)).raise_for_status().json()
                if status["state"] == "active":
                    break
                await asyncio.sleep(0.1 + status["position"] * 0.01)
            headers["X-Queue-Pass"] = status["checkout_pass"]
            inside.add(place)
            most_inside = max(most_inside, len(inside))
            (await call("GET", "checkout", headers)).raise_for_status()
            inside.remove(place)
            reply = await call("POST", "checkout", headers)
            # 410 if the server died after placing the order but before answering.
            assert reply.status_code in (200, 410)
            orders.append(place)
            if len(orders) == BUYERS // 3:
                alive.remove(urls[0])
                processes[0].kill()

        async def sample() -> None:
            while len(orders) < BUYERS:
                sampled.append(await clockwork.active())
                await asyncio.sleep(0.01)

        http.cookies.jar.set_policy(NoCookies())  # every join is a different browser
        async with asyncio.timeout(300):
            await asyncio.gather(sample(), *(buyer() for _ in range(BUYERS)))
        with pytest.raises(httpx.TransportError):
            await http.get(f"{urls[0]}/stats")  # it really is dead
        stats = Stats(**(await http.get(f"{urls[1]}/stats")).raise_for_status().json())

    assert most_inside <= LIMIT
    assert max(sampled) <= LIMIT
    assert sorted(orders) == list(range(1, BUYERS + 1))
    assert (stats.finished, stats.waiting, stats.active) == (BUYERS, 0, 0)
