"""Simulated buyers for the demo page. They call the waiting room directly, not over HTTP."""

import asyncio
import random
import secrets

from redis.exceptions import RedisError

from queuepass.admitter import Admitter
from queuepass.connections import connect
from queuepass.pacing import poll_delay_s
from queuepass.room import Active, Waiting, WaitingRoom
from queuepass.settings import Settings

SERVERS = "ABCD"  # D is the app that serves the page

# What the page draws for each buyer. The simulated buyers report it themselves.
WAITING, ACTIVE, FINISHED, LEFT, SILENT, LOST = "w", "a", "f", "l", "s", "x"


class Crowd:
    def __init__(self, redis_url: str, settings: Settings, this_app: Admitter) -> None:
        self._settings = settings
        self.event = next(iter(settings.events))
        # Three more app servers in this process, each with its own connections and admission loop.
        self._clients = [connect(redis_url, connections=8, timeout_s=30) for _ in SERVERS[:-1]]
        self.rooms = [WaitingRoom(client, self.event, settings.timing) for client in self._clients]
        self._own = [Admitter([room], settings.admit_interval_s) for room in self.rooms]
        self.admitters = [*self._own, this_app]
        self._loops: list[asyncio.Task[None]] = []
        self._buyers: set[asyncio.Task[None]] = set()
        self._states: dict[int, str] = {}

    async def start_servers(self) -> None:
        self._loops = [asyncio.create_task(admitter.run()) for admitter in self._own]

    async def close(self) -> None:
        self.close_every_page()
        for loop in self._loops:
            loop.cancel()
        await asyncio.gather(*self._loops, return_exceptions=True)
        for client in self._clients:
            await client.aclose()

    @property
    def running(self) -> bool:
        return bool(self._buyers)

    def arrive(self, count: int) -> None:
        self._states = {}
        for _ in range(count):
            task = asyncio.create_task(self._buyer(self._states))
            self._buyers.add(task)
            task.add_done_callback(self._buyers.discard)

    def close_every_page(self) -> None:
        """Nobody says goodbye. The room has to notice by itself."""
        for task in self._buyers:
            task.cancel()
        for place, state in self._states.items():
            if state in (WAITING, ACTIVE):
                self._states[place] = SILENT

    def picture(self) -> str:
        """One letter per buyer in order of arrival."""
        return "".join(self._states[place] for place in sorted(self._states))

    async def _buyer(self, states: dict[int, str]) -> None:
        me = secrets.token_urlsafe(8)
        # 80% buy. The rest leave the line, close the page while waiting, or vanish at checkout.
        plan = random.choices(("buy", "leave", "close", "vanish"), weights=(80, 8, 7, 5))[0]
        patience_s = random.uniform(3, 40)
        started = asyncio.get_running_loop().time()
        await asyncio.sleep(random.uniform(0, 2))
        try:
            place, _ = await self._server().join(me)
            states[place] = WAITING
            while isinstance(status := await self._server().heartbeat(me, place), Waiting):
                if asyncio.get_running_loop().time() - started > patience_s:
                    if plan == "leave":
                        await self._server().release(me, place, "left")
                        states[place] = LEFT
                        return
                    if plan == "close":
                        states[place] = SILENT
                        return
                s = self._settings
                delay = poll_delay_s(
                    status.position, status.limit, s.poll_fastest_s, s.poll_slowest_s
                )
                await asyncio.sleep(delay)
            if not isinstance(status, Active):
                states[place] = LOST
                return
            if plan == "vanish":
                states[place] = SILENT
                return
            states[place] = ACTIVE
            await asyncio.sleep(random.uniform(2, 6))
            index = random.randrange(len(self.rooms))
            finished = await self.rooms[index].release(me, place, "finished")
            states[place] = FINISHED if finished else LOST
            self.admitters[index].nudge()
        except RedisError:
            return  # as if the page had crashed

    def _server(self) -> WaitingRoom:
        """Like a load balancer without sticky sessions: any server, every time."""
        return random.choice(self.rooms)
