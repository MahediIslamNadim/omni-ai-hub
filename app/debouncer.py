"""Async per-contact message debouncer to merge rapid multi-message bursts."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from app.processor import InboundMessage

logger = logging.getLogger("omni_ai_hub.debouncer")

FlushCallback = Callable[[int, InboundMessage, int], Awaitable[None]]


@dataclass
class _PendingBatch:
    contact_id: int
    messages: list[InboundMessage] = field(default_factory=list)
    timer_task: asyncio.Task | None = None


class MessageDebouncer:
    """Buffers rapid messages from the same customer and flushes them as one merged turn."""

    def __init__(self, on_flush: FlushCallback) -> None:
        self._on_flush = on_flush
        self._batches: dict[tuple[str, str], _PendingBatch] = {}
        self._lock = asyncio.Lock()

    async def enqueue(
        self,
        contact_id: int,
        item: InboundMessage,
        delay_seconds: float,
    ) -> None:
        """Add an inbound message to the contact's debounce buffer or flush immediately if delay <= 0."""
        clamped_delay = max(0.0, min(30.0, float(delay_seconds)))
        if clamped_delay <= 0.0:
            await self._on_flush(contact_id, item, 1)
            return

        key = (item.platform, item.sender_id)
        async with self._lock:
            batch = self._batches.get(key)
            if batch is None:
                batch = _PendingBatch(contact_id=contact_id)
                self._batches[key] = batch
            batch.contact_id = contact_id
            batch.messages.append(item)

            if batch.timer_task and not batch.timer_task.done():
                batch.timer_task.cancel()

            batch.timer_task = asyncio.create_task(
                self._wait_and_flush(key, clamped_delay),
                name=f"debounce-{item.platform}-{item.sender_id}",
            )

    async def _wait_and_flush(self, key: tuple[str, str], delay_seconds: float) -> None:
        try:
            await asyncio.sleep(delay_seconds)
        except asyncio.CancelledError:
            return
        await self._flush_key(key)

    async def _flush_key(self, key: tuple[str, str]) -> None:
        async with self._lock:
            batch = self._batches.pop(key, None)
        if not batch or not batch.messages:
            return

        merged_text = "\n".join(m.text.strip() for m in batch.messages if m.text.strip())
        merged_attachments = [att for m in batch.messages for att in m.attachments]
        latest = batch.messages[-1]
        merged_item = InboundMessage(
            platform=latest.platform,
            sender_id=latest.sender_id,
            sender_name=latest.sender_name,
            external_msg_id=latest.external_msg_id,
            text=merged_text,
            attachments=merged_attachments,
        )
        try:
            await self._on_flush(batch.contact_id, merged_item, len(batch.messages))
        except Exception:
            logger.exception("Failed flushing debounced batch for %s", key)

    async def flush_all(self) -> None:
        """Cancel timers and immediately flush all pending batches (used on graceful shutdown)."""
        async with self._lock:
            keys = list(self._batches.keys())
            for batch in self._batches.values():
                if batch.timer_task and not batch.timer_task.done():
                    batch.timer_task.cancel()
        for key in keys:
            await self._flush_key(key)

    def pending_count(self) -> int:
        return len(self._batches)
