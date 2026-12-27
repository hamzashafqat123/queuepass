"""The HTTP API, one server in this process."""

import time
from collections.abc import Callable, Iterator
from contextlib import ExitStack

import httpx
import pytest
from conftest import Clockwork
from fastapi.testclient import TestClient

from queuepass.api import create_app
from queuepass.settings import Settings

type Browser = TestClient


@pytest.fixture
def new_browser(
    redis_url: str, event: str, clockwork: Clockwork
) -> Iterator[Callable[[], Browser]]:
    settings = Settings(
        events={event: 1},
        secrets=["test-secret-" * 4],
        redis_url=redis_url,
        admit_interval_s=0.05,
        redis_timeout_s=60,
        secure_cookies=False,
    )
    with ExitStack() as stack:
        # Each browser gets its own app on the same Redis, so requests also cross servers.
        def make() -> Browser:
            return stack.enter_context(
                TestClient(create_app(settings), base_url=f"http://testserver/events/{event}/")
            )

        yield make


def join(browser: Browser) -> dict[str, str]:
    reply = browser.post("join")
    assert reply.is_success, reply.text
    return {"X-Queue-Ticket": reply.json()["ticket"]}


def wait_until_active(browser: Browser, ticket: dict[str, str]) -> dict[str, str]:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        body = browser.post("heartbeat", headers=ticket).raise_for_status().json()
        if body["state"] == "active":
            return {**ticket, "X-Queue-Pass": body["checkout_pass"]}
        time.sleep(0.02)
    raise AssertionError("never admitted")


def assert_problem(reply: httpx.Response, status: int, code: str) -> None:
    assert reply.status_code == status, reply.text
    assert reply.headers["content-type"] == "application/problem+json"
    assert reply.json()["code"] == code


def test_from_arrival_to_order(new_browser: Callable[[], Browser]) -> None:
    ann, bob = new_browser(), new_browser()
    ann_pass = wait_until_active(ann, join(ann))
    bob_ticket = join(bob)
    waiting = bob.post("heartbeat", headers=bob_ticket).json()
    assert waiting["state"] == "waiting"
    assert (waiting["place"], waiting["position"]) == (2, 1)
    assert waiting["estimated_wait_s"] is None and waiting["checkout_pass"] is None
    assert 1600 <= waiting["poll_after_ms"] <= 4800

    assert ann.get("checkout", headers=ann_pass).json()["time_left_ms"] > 0
    assert ann.post("checkout", headers=ann_pass).json()["message"] == "Order placed."
    wait_until_active(bob, bob_ticket)
    assert bob.get("stats").json()["finished"] == 1


def test_refreshing_keeps_the_place(new_browser: Callable[[], Browser]) -> None:
    browser = new_browser()
    assert browser.get("").status_code == 200  # the page sets the cookie
    first, second = browser.post("join"), browser.post("join")
    assert (first.status_code, second.status_code) == (201, 200)
    assert first.json() == second.json()
    assert "HttpOnly" in new_browser().get("").headers["set-cookie"]


def test_a_changed_cookie_is_a_new_browser(new_browser: Callable[[], Browser]) -> None:
    browser = new_browser()
    browser.cookies.set("queuepass_browser", "someone.else")
    assert browser.post("join").status_code == 201


def test_a_pass_cannot_be_used_twice(new_browser: Callable[[], Browser]) -> None:
    ann = new_browser()
    ann_pass = wait_until_active(ann, join(ann))
    assert ann.post("checkout", headers=ann_pass).status_code == 200
    assert_problem(ann.post("checkout", headers=ann_pass), 410, "slot_over")
    assert_problem(ann.get("checkout", headers=ann_pass), 410, "slot_over")
    assert_problem(ann.post("heartbeat", headers=ann_pass), 410, "place_gone")


def test_a_pass_cannot_be_shared(new_browser: Callable[[], Browser]) -> None:
    ann, bob = new_browser(), new_browser()
    ann_pass = wait_until_active(ann, join(ann))
    stolen = {**join(bob), "X-Queue-Pass": ann_pass["X-Queue-Pass"]}
    assert_problem(bob.post("checkout", headers=stolen), 403, "invalid_pass")
    only_pass = {"X-Queue-Pass": ann_pass["X-Queue-Pass"]}
    assert_problem(bob.post("checkout", headers=only_pass), 401, "invalid_ticket")


def test_a_pass_cannot_be_forged(new_browser: Callable[[], Browser]) -> None:
    ann = new_browser()
    ticket = join(ann)
    for fake in ("", "a.b", ticket["X-Queue-Ticket"]):
        reply = ann.post("checkout", headers={**ticket, "X-Queue-Pass": fake})
        assert_problem(reply, 403, "invalid_pass")


async def test_a_pass_ends_with_the_slot(
    new_browser: Callable[[], Browser], clockwork: Clockwork
) -> None:
    ann = new_browser()
    ann_pass = wait_until_active(ann, join(ann))
    buyer = ann.app.state.signer.read("pass", ann_pass["X-Queue-Pass"])["buyer"]  # type: ignore[attr-defined]
    await clockwork.runs_out_of_time(buyer)
    assert_problem(ann.get("checkout", headers=ann_pass), 410, "slot_over")
    assert_problem(ann.post("checkout", headers=ann_pass), 410, "slot_over")


def test_leaving(new_browser: Callable[[], Browser]) -> None:
    ann = new_browser()
    ticket = join(ann)
    assert ann.delete("place", headers=ticket).status_code == 204
    assert ann.delete("place", headers=ticket).status_code == 204
    assert_problem(ann.post("heartbeat", headers=ticket), 410, "place_gone")
    assert ann.post("join").json()["place"] == 2


def test_unknown_event_and_missing_ticket(new_browser: Callable[[], Browser]) -> None:
    ann = new_browser()
    assert_problem(ann.post("http://testserver/events/nothing/join"), 404, "unknown_event")
    assert_problem(ann.post("heartbeat"), 401, "invalid_ticket")
    assert_problem(ann.get("http://testserver/nowhere"), 404, "http_error")
    assert ann.get("http://testserver/demo/state").status_code == 404  # demo routes are off


def test_when_redis_is_down_nobody_gets_in() -> None:
    from queuepass.connections import EmbeddedRedis

    store = EmbeddedRedis()
    settings = Settings(events={"concert": 1}, secrets=["test-secret-" * 4], redis_url=store.url)
    with TestClient(create_app(settings), base_url="http://testserver/events/concert/") as ann:
        ann_pass = wait_until_active(ann, join(ann))
        store.close()
        # Existing connections of the emulator live on in their threads, so drop them.
        ann.portal.call(ann.app.state.redis.connection_pool.disconnect)  # type: ignore[union-attr,attr-defined]
        for reply in (
            ann.post("join"),
            ann.post("heartbeat", headers=ann_pass),
            ann.post("checkout", headers=ann_pass),
            ann.get("http://testserver/health"),
        ):
            assert_problem(reply, 503, "store_unavailable")
            assert reply.headers["retry-after"] == "5"
