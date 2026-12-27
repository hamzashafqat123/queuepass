"""Settings, read from environment variables. See .env.example."""

import os
import re
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field

from queuepass.room import Timing


@dataclass(frozen=True)
class Settings:
    events: dict[str, int]  # name -> how many buyers may be active
    secrets: list[str]
    redis_url: str | None = None  # None starts the embedded emulator; demo only
    demo: bool = False
    # Browsers slow background tabs down to about one timer a minute, so both of these are longer.
    heartbeat_s: float = 90
    claim_s: float = 90
    slot_s: float = 480
    poll_fastest_s: float = 2
    poll_slowest_s: float = 20
    admit_interval_s: float = 0.5
    redis_timeout_s: float = 3
    secure_cookies: bool = True
    timing: Timing = field(init=False)

    def __post_init__(self) -> None:
        for name, limit in self.events.items():
            if not re.fullmatch(r"[a-z0-9-]{1,40}", name):
                raise ValueError(f"Event name {name!r} may only use a-z, 0-9 and hyphens.")
            if not 1 <= limit <= 10_000:
                raise ValueError(f"The limit for {name} must be between 1 and 10,000.")
        # 1.2 is the jitter. A buyer must be able to lose one request and still be in time.
        if 2 * 1.2 * self.poll_slowest_s > min(self.heartbeat_s, self.claim_s):
            raise ValueError("Heartbeat and claim times must allow for two of the slowest polls.")
        if min(self.poll_fastest_s, self.slot_s, self.admit_interval_s, self.redis_timeout_s) <= 0:
            raise ValueError("Times must be positive.")
        if not self.demo and self.redis_url is None:
            raise ValueError(
                "Set QUEUEPASS_REDIS_URL, or QUEUEPASS_DEMO=1 to try it without Redis."
            )
        timing = Timing(
            heartbeat_ms=round(self.heartbeat_s * 1000),
            claim_ms=round(self.claim_s * 1000),
            slot_ms=round(self.slot_s * 1000),
        )
        object.__setattr__(self, "timing", timing)


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    demo = env.get("QUEUEPASS_DEMO") == "1"
    # The demo runs fast, so a whole sale fits in about two minutes.
    default = (
        dict(HEARTBEAT=20.0, CLAIM=20.0, SLOT=12.0, FASTEST=1.0, SLOWEST=8.0)
        if demo
        else dict(HEARTBEAT=90.0, CLAIM=90.0, SLOT=480.0, FASTEST=2.0, SLOWEST=20.0)
    )

    def seconds(name: str, fallback: float) -> float:
        return float(env.get(f"QUEUEPASS_{name}_SECONDS") or fallback)

    events: dict[str, int] = {}
    for item in (env.get("QUEUEPASS_EVENTS") or ("demo=100" if demo else "")).split(","):
        if item.strip():
            name, _, limit = item.partition("=")
            events[name.strip()] = int(limit)
    if not events:
        raise ValueError("Set QUEUEPASS_EVENTS, for example concert=100")

    keys = [key.strip() for key in env.get("QUEUEPASS_SECRETS", "").split(",") if key.strip()]
    if not keys and demo:
        keys = [secrets.token_hex(32)]
    return Settings(
        events=events,
        secrets=keys,
        redis_url=env.get("QUEUEPASS_REDIS_URL") or None,
        demo=demo,
        heartbeat_s=seconds("HEARTBEAT", default["HEARTBEAT"]),
        claim_s=seconds("CLAIM", default["CLAIM"]),
        slot_s=seconds("SLOT", default["SLOT"]),
        poll_fastest_s=seconds("POLL_FASTEST", default["FASTEST"]),
        poll_slowest_s=seconds("POLL_SLOWEST", default["SLOWEST"]),
        admit_interval_s=seconds("ADMIT_INTERVAL", 0.5),
        redis_timeout_s=seconds("REDIS_TIMEOUT", 3.0),
        secure_cookies=env.get("QUEUEPASS_SECURE_COOKIES", "0" if demo else "1") == "1",
    )
