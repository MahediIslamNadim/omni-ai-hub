"""Real-time WebSocket hub for live dashboard inbox updates and notifications.

Uses concurrent per-client bounded timeouts so slow or half-open mobile
connections never stall webhook processing or healthy dashboard clients.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

from app.database import utc_now

logger = logging.getLogger("omni_ai_hub.realtime")

DEFAULT_SEND_TIMEOUT_SECONDS = 3.0
DEFAULT_MAX_CONNECTIONS = 100


class RealtimeHub:
    """Manages authenticated dashboard WebSocket connections and non-blocking JSON broadcasts."""

    def __init__(
        self,
        *,
        send_timeout: float = DEFAULT_SEND_TIMEOUT_SECONDS,
        max_connections: int = DEFAULT_MAX_CONNECTIONS,
    ) -> None:
        self._connections: set[WebSocket] = set()
        self._send_timeout = max(0.05, float(send_timeout))
        self._max_connections = max(1, int(max_connections))
        self._total_broadcasts = 0
        self._total_delivered = 0
        self._total_pruned = 0

    @property
    def active_count(self) -> int:
        return len(self._connections)

    def get_stats(self) -> dict[str, int]:
        return {
            "active_connections": len(self._connections),
            "max_connections": self._max_connections,
            "total_broadcasts": self._total_broadcasts,
            "total_delivered": self._total_delivered,
            "total_pruned": self._total_pruned,
        }

    async def connect(self, websocket: WebSocket) -> bool:
        """Accept and register a WebSocket client; reject cleanly if connection cap is reached."""
        if len(self._connections) >= self._max_connections:
            logger.warning("WebSocket connection limit reached (%d); rejecting new client", self._max_connections)
            try:
                await websocket.close(code=1013, reason="Server connection limit reached")
            except Exception:
                pass
            return False
        await websocket.accept()
        self._connections.add(websocket)
        return True

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def _send_one(self, ws: WebSocket, payload: dict[str, Any]) -> bool:
        try:
            await asyncio.wait_for(ws.send_json(payload), timeout=self._send_timeout)
            return True
        except Exception as exc:
            logger.debug("Pruning slow or disconnected WebSocket client: %s", exc)
            return False

    async def broadcast(self, event_type: str, data: dict[str, Any]) -> int:
        """Broadcast a structured event concurrently to all connected clients, pruning dead/stalled sockets."""
        self._total_broadcasts += 1
        if not self._connections:
            return 0
        payload = {
            "type": event_type,
            "data": data,
            "ts": utc_now(),
        }
        clients = list(self._connections)
        results = await asyncio.gather(*(self._send_one(ws, payload) for ws in clients))

        delivered = 0
        for ws, ok in zip(clients, results):
            if ok:
                delivered += 1
            else:
                self._connections.discard(ws)
                self._total_pruned += 1

        self._total_delivered += delivered
        return delivered

    async def close_all(self, code: int = 1001, reason: str = "Server shutting down") -> int:
        """Gracefully close all active WebSocket connections during server shutdown/restart."""
        clients = list(self._connections)
        self._connections.clear()
        closed = 0

        async def _close_one(ws: WebSocket) -> bool:
            try:
                await asyncio.wait_for(ws.close(code=code, reason=reason), timeout=1.0)
                return True
            except Exception:
                return False

        if clients:
            results = await asyncio.gather(*(_close_one(ws) for ws in clients))
            closed = sum(1 for ok in results if ok)
        return closed
