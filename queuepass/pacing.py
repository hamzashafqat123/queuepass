"""How long a buyer probably has to wait, and when their page should ask again. Plain arithmetic."""

import math
import random

_ENOUGH_SLOTS = 5
_ENOUGH_MS = 5_000


def estimate_wait_s(position: int, slots_ended: int, measured_ms: int) -> int | None:
    """Assume slots keep being freed at the recent rate. None until there is a rate to go by.

    It cannot know that buyers ahead will give up (the wait is then shorter) or that the next
    buyers will be slower (longer).
    """
    if slots_ended < _ENOUGH_SLOTS or measured_ms < _ENOUGH_MS:
        return None
    return math.ceil(position * measured_ms / slots_ended / 1000)


def poll_delay_s(position: int, limit: int, fastest_s: float, slowest_s: float) -> float:
    """Ask often near the front and rarely at the back, with 20% jitter either way.

    Without jitter, buyers who arrived together would keep asking together.
    """
    rounds_away = position / max(limit, 1)
    return min(fastest_s * (1 + rounds_away), slowest_s) * random.uniform(0.8, 1.2)
