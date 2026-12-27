"""One rule per test."""

import asyncio

import pytest
from conftest import PATIENT, Clockwork, Servers

from queuepass.room import Active, Gone, Timing, UnknownEvent, Waiting, WaitingRoom


@pytest.fixture
async def room(servers: Servers) -> WaitingRoom:
    [room] = servers.start(1)
    await room.open(2)
    return room


async def enter(room: WaitingRoom, buyer: str) -> int:
    """Join, be admitted and show up."""
    place, _ = await room.join(buyer)
    await room.admit()
    assert isinstance(await room.heartbeat(buyer, place), Active)
    return place


async def test_joining_again_keeps_the_place(room: WaitingRoom) -> None:
    assert await room.join("ann") == (1, True)
    assert await room.join("bob") == (2, True)
    assert await room.join("ann") == (1, False)
    await room.admit()
    assert await room.join("ann") == (1, False)
    assert (await room.stats()).arrivals == 2


async def test_joining_on_many_servers_at_once_gives_one_place(servers: Servers) -> None:
    rooms = servers.start(4)
    await rooms[0].open(1)
    replies = await asyncio.gather(*(room.join("ann") for room in rooms * 10))
    assert {place for place, _ in replies} == {1}
    assert sum(is_new for _, is_new in replies) == 1


async def test_position_counts_only_the_buyers_still_ahead(room: WaitingRoom) -> None:
    for name in ("ann", "bob", "cat"):
        await room.join(name)
    await room.release("ann", 1, "left")
    status = await room.heartbeat("cat", 3)
    assert isinstance(status, Waiting) and status.position == 2


async def test_a_silent_buyer_is_removed(room: WaitingRoom, clockwork: Clockwork) -> None:
    for name in ("ann", "bob", "cat"):
        await room.join(name)
    await clockwork.goes_silent("ann")
    assert [a.buyer for a in (await room.admit()).admitted] == ["bob", "cat"]
    assert await room.heartbeat("ann", 1) == Gone()
    assert (await room.stats()).dropped == 1
    assert await room.join("ann") == (4, True)


async def test_silent_buyers_deep_in_the_line_are_removed_too(
    room: WaitingRoom, clockwork: Clockwork
) -> None:
    for name in ("ann", "bob", "cat", "dan", "eve"):
        await room.join(name)
    await clockwork.goes_silent("dan")
    await room.admit()
    status = await room.heartbeat("eve", 5)
    assert isinstance(status, Waiting) and status.position == 2


async def test_a_crowd_of_silent_buyers_cannot_get_in(
    servers: Servers, clockwork: Clockwork
) -> None:
    """More silent buyers at the front than one run may handle."""
    [room] = servers.start(1, batch=5)
    await room.open(2)
    names = [f"silent-{i}" for i in range(23)]
    for name in names:
        await room.join(name)
    await room.join("ann")
    await clockwork.goes_silent(*names)
    admitted = []
    while (result := await room.admit()).more:
        admitted += result.admitted
    admitted += result.admitted
    assert [a.buyer for a in admitted] == ["ann"]
    assert (await room.stats()).dropped == 23


async def test_silence_really_is_measured_in_time(servers: Servers, clockwork: Clockwork) -> None:
    [room] = servers.start(1, Timing(heartbeat_ms=500, claim_ms=600_000, slot_ms=600_000))
    await room.open(1)
    await enter(room, "in the room")
    await room.join("ann")
    async with asyncio.timeout(120):
        while (await room.stats()).dropped == 0:
            await asyncio.sleep(0.02)
            await clockwork.forget_the_last_run()
            await room.admit()
    assert (await room.stats()).active == 1


async def test_an_outage_does_not_empty_the_line(room: WaitingRoom, clockwork: Clockwork) -> None:
    await enter(room, "in the room")
    await enter(room, "in the room too")
    for name in ("ann", "bob"):
        await room.join(name)
    await clockwork.outage("ann", "bob")
    await room.admit()
    status = await room.heartbeat("bob", 4)
    assert isinstance(status, Waiting) and status.position == 2
    # Ann stays silent even with the extra time, so she is gone after all.
    await clockwork.patience_ends()
    await room.admit()
    assert await room.heartbeat("ann", 3) == Gone()
    assert await room.heartbeat("bob", 4) != Gone()


async def test_a_buyer_who_never_shows_up_loses_the_slot(
    room: WaitingRoom, clockwork: Clockwork
) -> None:
    await room.set_limit(1)
    await room.join("ann")
    await room.join("bob")
    await room.admit()
    await clockwork.runs_out_of_time("ann")
    assert [a.buyer for a in (await room.admit()).admitted] == ["bob"]
    stats = await room.stats()
    assert (stats.no_show, stats.expired) == (1, 0)


async def test_showing_up_starts_the_full_time_once(servers: Servers, clockwork: Clockwork) -> None:
    [room] = servers.start(1, Timing(heartbeat_ms=60_000, claim_ms=60_000, slot_ms=3_600_000))
    await room.open(1)
    await room.join("ann")
    await room.admit()
    first = await room.heartbeat("ann", 1)
    assert isinstance(first, Active) and first.left_ms == 3_600_000
    less_time = first.ends_at_ms - 600_000
    await clockwork.slot_ends_at("ann", less_time)
    second = await room.heartbeat("ann", 1)
    assert isinstance(second, Active) and second.ends_at_ms == less_time


async def test_time_is_up_even_before_anyone_clears_the_slot(
    room: WaitingRoom, clockwork: Clockwork
) -> None:
    place = await enter(room, "ann")
    await clockwork.runs_out_of_time("ann")
    assert await room.time_left_ms("ann", place) == 0
    assert await room.heartbeat("ann", place) == Gone()
    assert not await room.release("ann", place, "finished")
    assert await room.join("ann") == (2, True)
    assert (await room.stats()).expired == 1


async def test_only_one_checkout_succeeds(servers: Servers) -> None:
    rooms = servers.start(4)
    await rooms[0].open(1)
    place = await enter(rooms[0], "ann")
    replies = await asyncio.gather(*(r.release("ann", place, "finished") for r in rooms * 10))
    assert replies.count(True) == 1
    assert (await rooms[0].stats()).finished == 1


async def test_a_place_from_an_earlier_visit_is_worthless(room: WaitingRoom) -> None:
    old = await enter(room, "ann")
    await room.release("ann", old, "finished")
    new = await enter(room, "ann")
    assert await room.heartbeat("ann", old) == Gone()
    assert await room.time_left_ms("ann", old) == 0
    assert not await room.release("ann", old, "finished")
    assert await room.release("ann", new, "finished")


async def test_nobody_can_check_out_from_the_line(room: WaitingRoom) -> None:
    await room.join("ann")
    assert await room.time_left_ms("ann", 1) == 0
    assert not await room.release("ann", 1, "finished")
    await room.admit()  # let in, but has not shown up, so no pass exists yet
    assert await room.time_left_ms("ann", 1) == 0
    assert not await room.release("ann", 1, "finished")


async def test_lowering_the_limit_removes_nobody(room: WaitingRoom) -> None:
    await enter(room, "ann")
    await enter(room, "bob")
    await room.join("cat")
    await room.set_limit(1)
    assert (await room.admit()).active == 2
    await room.release("ann", 1, "finished")
    assert (await room.admit()).admitted == []
    await room.release("bob", 2, "finished")
    assert [a.buyer for a in (await room.admit()).admitted] == ["cat"]


async def test_opening_an_open_room_keeps_its_limit(room: WaitingRoom) -> None:
    await room.set_limit(7)
    await room.open(2)
    assert (await room.stats()).limit == 7


async def test_ended_slots_are_counted_for_the_estimate(
    room: WaitingRoom, clockwork: Clockwork
) -> None:
    for i in range(3):
        place = await enter(room, f"buyer-{i}")
        await room.release(f"buyer-{i}", place, "finished")
    await room.join("ann")

    async def ended() -> int:
        status = await room.heartbeat("ann", 4)
        assert isinstance(status, Waiting)
        return status.slots_ended

    # A window may turn over by itself during the test, which moves the counts at most one step.
    assert await ended() == 3
    await clockwork.next_window()
    assert await ended() in (0, 3)
    await clockwork.next_window()
    await clockwork.next_window()
    assert await ended() == 0


async def test_a_room_nobody_opened(servers: Servers) -> None:
    [room] = servers.start(1, PATIENT)
    for call in (room.join("ann"), room.admit(), room.stats()):
        with pytest.raises(UnknownEvent):
            await call
