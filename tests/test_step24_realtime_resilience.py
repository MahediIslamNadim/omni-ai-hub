"""Tests for Step 24: RealtimeHub concurrent bounded-timeout broadcasts, connection cap, stats, and graceful shutdown."""

from __future__ import annotations

import asyncio
from typing import Any

from app.realtime import RealtimeHub


class _FakeWebSocket:
    def __init__(self, *, delay: float = 0.0, fail: bool = False) -> None:
        self.delay = delay
        self.fail = fail
        self.accepted = False
        self.closed = False
        self.close_code: int | None = None
        self.sent: list[dict[str, Any]] = []

    async def accept(self) -> None:
        self.accepted = True

    async def send_json(self, payload: dict[str, Any]) -> None:
        if self.delay > 0:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise ConnectionResetError("socket closed")
        self.sent.append(payload)

    async def close(self, code: int = 1000, reason: str = "") -> None:
        self.closed = True
        self.close_code = code


def test_realtime_broadcast_prunes_stalled_and_broken_clients_without_blocking_healthy_ones() -> None:
    async def _run() -> None:
        hub = RealtimeHub(send_timeout=0.06)
        healthy = _FakeWebSocket()
        stalled = _FakeWebSocket(delay=2.0)  # simulates half-open mobile socket
        broken = _FakeWebSocket(fail=True)

        assert await hub.connect(healthy) is True  # type: ignore[arg-type]
        assert await hub.connect(stalled) is True  # type: ignore[arg-type]
        assert await hub.connect(broken) is True  # type: ignore[arg-type]
        assert hub.active_count == 3

        delivered = await hub.broadcast("message_received", {"id": 42})
        assert delivered == 1
        assert len(healthy.sent) == 1
        assert healthy.sent[0]["type"] == "message_received"
        assert healthy.sent[0]["data"] == {"id": 42}
        assert hub.active_count == 1

        stats = hub.get_stats()
        assert stats["total_broadcasts"] == 1
        assert stats["total_delivered"] == 1
        assert stats["total_pruned"] == 2

    asyncio.run(_run())


def test_realtime_enforces_max_connections_and_graceful_close_all() -> None:
    async def _run() -> None:
        hub = RealtimeHub(max_connections=2)
        ws1 = _FakeWebSocket()
        ws2 = _FakeWebSocket()
        ws3 = _FakeWebSocket()

        assert await hub.connect(ws1) is True  # type: ignore[arg-type]
        assert await hub.connect(ws2) is True  # type: ignore[arg-type]
        assert await hub.connect(ws3) is False  # type: ignore[arg-type]
        assert ws3.accepted is False
        assert ws3.closed is True
        assert ws3.close_code == 1013
        assert hub.active_count == 2

        closed_count = await hub.close_all()
        assert closed_count == 2
        assert hub.active_count == 0
        assert ws1.closed is True and ws1.close_code == 1001
        assert ws2.closed is True and ws2.close_code == 1001

    asyncio.run(_run())
