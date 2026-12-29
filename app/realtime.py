"""Real-time WebSocket hub for live dashboard inbox updates and notifications."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import WebSocket

from app.database import utc_now

logger = logging.getLogger("omni_ai_hub.realtime")


class RealtimeHub:
    """Manages authenticated dashboard WebSocket connections and safe JSON broadcasts."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    @property
    def active_count(self) -> int:
        return len(self._connections)

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def broadcast(self, event_type: str, data: dict[str, Any]) -> int:
        """Broadcast a structured event to all connected clients, pruning dead sockets."""
        if not self._connections:
            return 0
        payload = {
            "type": event_type,
            "data": data,
            "ts": utc_now(),
        }
        dead: list[WebSocket] = []
        delivered = 0
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
                delivered += 1
            except Exception as exc:
                logger.debug("Pruning disconnected WebSocket client: %s", exc)
                dead.append(ws)
        for ws in dead:
            self._connections.discard(ws)
        return delivered
