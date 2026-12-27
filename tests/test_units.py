"""Tokens, pacing and settings: no Redis involved."""

import base64
import json

import pytest

from queuepass.pacing import estimate_wait_s, poll_delay_s
from queuepass.settings import Settings, load_settings
from queuepass.tokens import InvalidToken, Signer

OLD, NEW = "old-" * 8, "new-" * 8


def test_a_token_survives_the_round_trip() -> None:
    signer = Signer([NEW])
    claims = signer.read("ticket", signer.sign("ticket", {"buyer": "ann", "place": 7}))
    assert (claims["buyer"], claims["place"]) == ("ann", 7)


def test_a_changed_token_is_refused() -> None:
    signer = Signer([NEW])
    body, mac = signer.sign("ticket", {"buyer": "ann", "place": 700}).split(".")
    claims = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    forged = json.dumps({**claims, "place": 1}).encode()
    with pytest.raises(InvalidToken):
        signer.read("ticket", base64.urlsafe_b64encode(forged).decode().rstrip("=") + "." + mac)


def test_a_ticket_is_not_a_pass() -> None:
    signer = Signer([NEW])
    with pytest.raises(InvalidToken, match="wrong kind"):
        signer.read("pass", signer.sign("ticket", {"buyer": "ann"}))


@pytest.mark.parametrize("junk", ["", ".", "a.b", "a.b.c", "é.é", "=.=", "x" * 5000, "{}.AAAA"])
def test_junk_is_refused_and_does_not_crash(junk: str) -> None:
    with pytest.raises(InvalidToken):
        Signer([NEW]).read("ticket", junk)


def test_a_secret_can_be_replaced_during_a_sale() -> None:
    before, during, after = Signer([OLD]), Signer([NEW, OLD]), Signer([NEW])
    old_ticket = before.sign("ticket", {"buyer": "ann"})
    assert during.read("ticket", old_ticket)
    assert after.read("ticket", during.sign("ticket", {"buyer": "ann"}))
    with pytest.raises(InvalidToken):
        after.read("ticket", old_ticket)


def test_a_short_secret_is_refused() -> None:
    with pytest.raises(ValueError):
        Signer(["short"])
    with pytest.raises(ValueError):
        Signer([])


def test_the_estimate() -> None:
    # 60 slots ended in 30 seconds is 2 a second, so the 100th buyer waits 50 seconds.
    assert estimate_wait_s(100, 60, 30_000) == 50
    assert estimate_wait_s(100, 4, 30_000) is None  # too few to go by
    assert estimate_wait_s(100, 60, 1_000) is None  # too early to go by


def test_polling_slows_down_with_distance_and_is_spread_out() -> None:
    near = [poll_delay_s(1, 100, 2, 20) for _ in range(500)]
    far = [poll_delay_s(50_000, 100, 2, 20) for _ in range(500)]
    assert min(near) >= 1.6 and max(near) <= 2.5
    assert min(far) >= 16 and max(far) <= 24
    assert len(set(far)) > 400


def test_settings_from_the_environment() -> None:
    settings = load_settings(
        {
            "QUEUEPASS_EVENTS": "concert=100, theatre=20",
            "QUEUEPASS_SECRETS": f"{NEW},{OLD}",
            "QUEUEPASS_REDIS_URL": "redis://redis:6379",
            "QUEUEPASS_SLOT_SECONDS": "300",
        }
    )
    assert settings.events == {"concert": 100, "theatre": 20}
    assert settings.secrets == [NEW, OLD]
    assert settings.timing.slot_ms == 300_000
    assert settings.secure_cookies and not settings.demo


@pytest.mark.parametrize(
    "change",
    [
        {"events": {"Bad Name": 1}},
        {"events": {"concert": 0}},
        {"heartbeat_s": 10},  # shorter than two polls: a buyer who stays would be removed
        {"claim_s": 10},
        {"slot_s": 0},
        {"redis_url": None},
    ],
)
def test_settings_that_cannot_work_stop_the_start(change: dict[str, object]) -> None:
    good: dict[str, object] = {
        "events": {"concert": 1},
        "secrets": [NEW],
        "redis_url": "redis://localhost",
    }
    Settings(**good)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        Settings(**{**good, **change})  # type: ignore[arg-type]


def test_production_needs_a_secret_and_an_event() -> None:
    with pytest.raises(ValueError):
        load_settings({})
    settings = load_settings({"QUEUEPASS_EVENTS": "a=1", "QUEUEPASS_REDIS_URL": "redis://x"})
    with pytest.raises(ValueError):
        Signer(settings.secrets)
