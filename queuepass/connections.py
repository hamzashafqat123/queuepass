"""Redis connections, and an embedded stand-in for machines without Redis."""

import threading

from redis.asyncio import BlockingConnectionPool, Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff


def connect(url: str, connections: int = 16, timeout_s: float = 3) -> Redis:
    """No automatic retries: after a timeout only the caller knows whether trying again is right."""
    pool = BlockingConnectionPool.from_url(
        url,
        max_connections=connections,
        timeout=timeout_s,
        socket_timeout=timeout_s,
        socket_connect_timeout=timeout_s,
        health_check_interval=30,
        retry=Retry(NoBackoff(), 0),
        decode_responses=True,
    )
    return Redis(connection_pool=pool)


class EmbeddedRedis:
    """fakeredis behind a real TCP port. An emulator for the demo and tests, not a database."""

    def __init__(self) -> None:
        from fakeredis import TcpFakeServer  # only installed with the demo extra

        self._server = TcpFakeServer(("127.0.0.1", 0), server_version=(7, 0))
        # Otherwise closing waits for every client, and an idle client never leaves on Windows.
        self._server.daemon_threads = True
        self._server.block_on_close = False
        self.url = f"redis://127.0.0.1:{self._server.server_address[1]}/0"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
