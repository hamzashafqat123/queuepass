"""The two promises, tested with several servers and a crowd that misbehaves.

1. Never more than N active buyers, however many servers admit at once.
2. First come, first served among the buyers who stay.
"""

import asyncio
import random
from dataclasses import dataclass, field

from conftest import Clockwork, Servers
from naive import NaiveRoom

from queuepass.room import Active, AdmitResult, Admitted, Waiting, WaitingRoom

BUYERS, LIMIT, SERVER_COUNT = 2000, 25, 4


@dataclass
class Buyer:
    name: str
    plan: str
    patience: int  # polls
    asked_at: float = 0
    answered_at: float = 0
    place: int = 0
    gave_up: bool = False
    finished: int = 0


@dataclass
class Sale:
    """A crowd, and what an outsider can observe about it."""

    rooms: list[WaitingRoom]
    clockwork: Clockwork
    dice: random.Random
    results: list[AdmitResult] = field(default_factory=list)
    sampled: list[int] = field(default_factory=list)
    inside: set[str] = field(default_factory=set)
    most_inside: int = 0
    vanished: set[str] = field(default_factory=set)
    over: bool = False
    gone_before_opening: int = 0
    doors: asyncio.Event = field(default_factory=asyncio.Event)

    def server(self) -> WaitingRoom:
        return self.dice.choice(self.rooms)

    async def visit(self, buyer: Buyer) -> None:
        now = asyncio.get_running_loop().time
        await asyncio.sleep(self.dice.uniform(0, 1))
        buyer.asked_at = now()
        buyer.place, _ = await self.server().join(buyer.name)
        buyer.answered_at = now()
        polls = 0
        while isinstance(status := await self.server().heartbeat(buyer.name, buyer.place), Waiting):
            polls += 1
            if buyer.plan in ("leave", "close page") and polls == buyer.patience:
                buyer.gave_up = True
                if buyer.plan == "leave":
                    await self.server().release(buyer.name, buyer.place, "left")
                else:
                    self.vanished.add(buyer.name)
                # The doors open once some have given up, so that holds on any machine.
                self.gone_before_opening += 1
                if self.gone_before_opening == 20:
                    self.doors.set()
                return
            await asyncio.sleep(0.05 + status.position * 0.01)
        assert isinstance(status, Active), f"{buyer} lost their place"

        self.inside.add(buyer.name)
        self.most_inside = max(self.most_inside, len(self.inside))
        await asyncio.sleep(self.dice.uniform(0, 0.02))
        self.inside.remove(buyer.name)
        if buyer.plan == "crash at checkout":
            buyer.gave_up = True
            self.vanished.add(buyer.name)
            return
        # An impatient double click, on two servers.
        clicks = [self.server().release(buyer.name, buyer.place, "finished") for _ in range(2)]
        buyer.finished = sum(await asyncio.gather(*clicks))

    async def admit_forever(self, room: WaitingRoom) -> None:
        await self.doors.wait()
        while not self.over:
            self.results.append(await room.admit())
            await asyncio.sleep(0.02)

    async def sample_forever(self) -> None:
        while not self.over:
            self.sampled.append(await self.clockwork.active())
            await asyncio.sleep(0.005)

    async def time_passes_for_the_vanished(self) -> None:
        while not self.over:
            for name in list(self.vanished):
                await self.clockwork.goes_silent(name)
                await self.clockwork.runs_out_of_time(name)
                if not await self.clockwork.holds_place(name):
                    self.vanished.discard(name)
            await asyncio.sleep(0.05)


async def test_a_whole_sale(servers: Servers, clockwork: Clockwork) -> None:
    dice = random.Random(8105)
    sale = Sale(servers.start(SERVER_COUNT), clockwork, dice)
    await sale.rooms[0].open(LIMIT)
    plans = dice.choices(
        ("buy", "leave", "close page", "crash at checkout"), weights=(76, 8, 8, 8), k=BUYERS
    )
    buyers = [Buyer(f"buyer-{i}", plan, dice.randint(1, 3)) for i, plan in enumerate(plans)]

    # Two admission loops on each server, so scripts really do compete.
    background = [asyncio.create_task(sale.admit_forever(r)) for r in sale.rooms * 2]
    background.append(asyncio.create_task(sale.sample_forever()))
    background.append(asyncio.create_task(sale.time_passes_for_the_vanished()))
    async with asyncio.timeout(600):
        await asyncio.gather(*(sale.visit(buyer) for buyer in buyers))
        while sale.vanished:
            await asyncio.sleep(0.05)
    stats = await sale.rooms[0].stats()
    sale.over = True
    await asyncio.gather(*background)

    # Promise 1, seen three ways: by the script right after each admission (the only step that adds
    # anyone), by a separate connection, and by the buyers themselves.
    assert max(result.active for result in sale.results) == LIMIT
    assert max(sale.sampled) <= LIMIT
    assert sale.most_inside <= LIMIT

    # Promise 2. Whoever was let in later had arrived later.
    admitted = sorted((a for r in sale.results for a in r.admitted), key=lambda a: a.number)
    assert [a.number for a in admitted] == list(range(1, len(admitted) + 1))
    places = [a.place for a in admitted]
    assert places == sorted(set(places))
    place_on_ticket = {buyer.name: buyer.place for buyer in buyers}
    assert all(a.place == place_on_ticket[a.buyer] for a in admitted)
    # Only buyers who gave up were passed over.
    let_in = {a.buyer for a in admitted}
    passed_over = [buyer for buyer in buyers if buyer.name not in let_in]
    assert passed_over and all(buyer.gave_up for buyer in passed_over)
    # Places follow real arrival: if one join was answered before another was sent, it is ahead.
    assert_places_follow_arrival(buyers)

    assert (stats.waiting, stats.active) == (0, 0)
    # Nobody who stayed was lost, and nobody bought twice.
    assert all(buyer.finished == (not buyer.gave_up) for buyer in buyers)
    assert stats.arrivals == BUYERS
    assert stats.finished == sum(buyer.finished for buyer in buyers)


def assert_places_follow_arrival(buyers: list[Buyer]) -> None:
    answered = sorted(buyers, key=lambda b: b.answered_at)
    highest_so_far, index = 0, 0
    for buyer in sorted(buyers, key=lambda b: b.asked_at):
        while answered[index].answered_at < buyer.asked_at:
            highest_so_far = max(highest_so_far, answered[index].place)
            index += 1
        assert buyer.place > highest_so_far


async def fill_line(room: WaitingRoom, count: int) -> None:
    for i in range(count):
        await room.join(f"buyer-{i}")


async def test_servers_admitting_at_once_fill_the_room_exactly(servers: Servers) -> None:
    rooms = servers.start(4)
    await rooms[0].open(10)
    await fill_line(rooms[0], 100)
    for round_number in range(10):
        results = await asyncio.gather(*(room.admit() for room in rooms * 5))
        admitted: list[Admitted] = sorted(
            (a for r in results for a in r.admitted), key=lambda a: a.place
        )
        first = round_number * 10 + 1
        assert [a.place for a in admitted] == list(range(first, first + 10))
        for a in admitted:
            await rooms[0].release(a.buyer, a.place, "left")


async def test_without_the_script_the_room_overfills(
    servers: Servers, clockwork: Clockwork
) -> None:
    """Four servers count at the same time, all see an empty room, and all fill it."""
    rooms = servers.start(4, kind=NaiveRoom)
    await rooms[0].open(10)
    await fill_line(rooms[0], 100)
    barrier = asyncio.Barrier(4)
    for room in rooms:
        room.everyone_has_counted = barrier
    await asyncio.gather(*(room.admit_naively() for room in rooms))
    assert await clockwork.active() == 40


async def test_the_version_without_the_script_is_right_when_alone(
    servers: Servers, clockwork: Clockwork
) -> None:
    """So it is only the gap between counting and moving that makes it wrong."""
    [room] = servers.start(1, kind=NaiveRoom)
    await room.open(10)
    await fill_line(room, 30)
    for _ in range(3):
        await room.admit_naively()
    assert await clockwork.active() == 10


async def test_the_limit_holds_while_it_is_being_changed(servers: Servers) -> None:
    rooms = servers.start(4)
    await rooms[0].open(20)
    await fill_line(rooms[0], 300)
    let_in: list[Admitted] = []

    async def server(room: WaitingRoom, seed: int) -> None:
        dice = random.Random(seed)
        while len(let_in) < 300:
            await room.set_limit(dice.randint(1, 20))
            result = await room.admit()
            if result.admitted:
                assert result.active <= result.limit
            let_in.extend(result.admitted)
            for a in result.admitted:
                await room.release(a.buyer, a.place, "left")

    async with asyncio.timeout(300):
        await asyncio.gather(*(server(room, seed) for seed, room in enumerate(rooms)))
    assert [a.place for a in sorted(let_in, key=lambda a: a.number)] == list(range(1, 301))
