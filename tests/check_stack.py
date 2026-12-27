"""Send real buyers through running servers and check both guarantees. Needs only Python.

python tests/check_stack.py concert http://127.0.0.1:8105 http://127.0.0.1:8106

CI runs this against the containers. The room must be unused and hold fewer buyers than come here.
"""

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from typing import Any

BUYERS, VANISH = 30, 3
DEADLINE_S = 180

event, *servers = sys.argv[1:]
started = time.monotonic()
let_in: list[int] = []
finished: list[int] = []
lock = threading.Lock()


def call(method: str, path: str, number: int, headers: dict[str, str] | None = None) -> Any:
    """Ask the servers in turn, as a load balancer would."""
    assert time.monotonic() - started < DEADLINE_S, "took too long"
    url = f"{servers[number % len(servers)]}/events/{event}/{path}"
    request = urllib.request.Request(url, method=method, headers=headers or {})
    with urllib.request.urlopen(request, timeout=30) as reply:
        return json.load(reply)


def buyer(number: int) -> None:
    joined = call("POST", "join", number)
    ticket = {"X-Queue-Ticket": joined["ticket"]}
    calls = number
    while True:
        calls += 1
        status = call("POST", "heartbeat", calls, ticket)
        if status["state"] == "active":
            break
        time.sleep(min(status["poll_after_ms"] / 1000, 1))
    with lock:
        let_in.append(joined["place"])
    if number < VANISH:
        return  # and the slot has to be freed without us
    time.sleep(0.5)
    call("POST", "checkout", calls + 1, {**ticket, "X-Queue-Pass": status["checkout_pass"]})
    with lock:
        finished.append(joined["place"])


def main() -> None:
    before = call("GET", "stats", 0)
    limit = before["limit"]
    assert before["arrivals"] == 0 and limit < BUYERS, before

    most_active, samples = 0, 0
    with ThreadPoolExecutor(BUYERS) as pool:
        visits = [pool.submit(buyer, number) for number in range(BUYERS)]
        while True:
            stats = call("GET", "stats", samples)
            samples += 1
            most_active = max(most_active, stats["active"])
            assert stats["active"] <= limit, stats
            if all(visit.done() for visit in visits) and stats["active"] == 0:
                break
            time.sleep(0.05)
        for visit in visits:
            visit.result()

    assert most_active == limit, f"never full: {most_active}"
    assert sorted(let_in) == list(range(1, BUYERS + 1))
    assert (stats["finished"], stats["expired"]) == (BUYERS - VANISH, VANISH), stats
    print(f"{BUYERS} buyers, at most {limit} at once ({samples} samples, highest {most_active}).")
    print(f"{len(finished)} bought. {VANISH} vanished at checkout and their slots were freed.")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as error:
        sys.exit(f"{error.url}: {error.code} {error.read().decode()}")
