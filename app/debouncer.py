"""Async per-contact message debouncer with FIFO flush serialization, anti-starvation batch cap, and medical fast-track."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from app import handoff
from app.processor import InboundMessage

logger = logging.getLogger("omni_ai_hub.debouncer")

FlushCallback = Callable[[int, InboundMessage, int], Awaitable[None]]

DEFAULT_MAX_BATCH_SIZE = 10


@dataclass
class _PendingBatch:
    contact_id: int
    messages: list[InboundMessage] = field(default_factory=list)
    timer_task: asyncio.Task | None = None


class MessageDebouncer:
    """Buffers rapid messages from the same customer and flushes them as one merged turn.

    Guarantees:
    - Strict per-contact FIFO serialization during flush (prevents concurrent out-of-order LLM replies).
    - Full concurrency across distinct contacts.
    - Anti-starvation max_batch_size cap so rapid bursts flush promptly.
    - Immediate zero-delay fast-track for urgent medical/post-op messages.
    """

    def __init__(
        self,
        on_flush: FlushCallback,
        *,
        max_batch_size: int = DEFAULT_MAX_BATCH_SIZE,
        fast_track_medical: bool = True,
    ) -> None:
        self._on_flush = on_flush
        self._max_batch_size = max(1, int(max_batch_size))
        self._fast_track_medical = bool(fast_track_medical)
        self._batches: dict[tuple[str, str], _PendingBatch] = {}
        self._contact_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._lock = asyncio.Lock()

    def _get_contact_lock(self, key: tuple[str, str]) -> asyncio.Lock:
        lock = self._contact_locks.get(key)
        if lock is None:
            lock = asyncio.Lock()
            self._contact_locks[key] = lock
        return lock

    async def _cleanup_contact_lock(self, key: tuple[str, str], lock: asyncio.Lock) -> None:
        async with self._lock:
            if self._contact_locks.get(key) is lock and not lock.locked() and key not in self._batches:
                self._contact_locks.pop(key, None)

    async def _invoke_serialized(
        self,
        key: tuple[str, str],
        contact_id: int,
        item: InboundMessage,
        merged_count: int,
    ) -> None:
        async with self._lock:
            contact_lock = self._get_contact_lock(key)
        try:
            async with contact_lock:
                await self._on_flush(contact_id, item, merged_count)
        except Exception:
            logger.exception("Failed flushing debounced batch for %s", key)
        finally:
            await self._cleanup_contact_lock(key, contact_lock)

    def _is_urgent_medical(self, item: InboundMessage) -> bool:
        if not self._fast_track_medical or not item.text:
            return False
        trigger = handoff.detect_handoff_trigger(item.text)
        return bool(trigger and trigger.category == "medical_urgent")

    async def enqueue(
        self,
        contact_id: int,
        item: InboundMessage,
        delay_seconds: float,
    ) -> None:
        """Add an inbound message to the contact's debounce buffer or flush immediately."""
        key = (item.platform, item.sender_id)
        clamped_delay = max(0.0, min(30.0, float(delay_seconds)))
        if clamped_delay <= 0.0:
            await self._invoke_serialized(key, contact_id, item, 1)
            return

        flush_immediately = False
        async with self._lock:
            batch = self._batches.get(key)
            if batch is None:
                batch = _PendingBatch(contact_id=contact_id)
                self._batches[key] = batch
            batch.contact_id = contact_id
            batch.messages.append(item)

            if batch.timer_task and not batch.timer_task.done():
                batch.timer_task.cancel()

            if len(batch.messages) >= self._max_batch_size or self._is_urgent_medical(item):
                flush_immediately = True
                batch.timer_task = asyncio.create_task(
                    self._flush_key(key),
                    name=f"debounce-fast-{item.platform}-{item.sender_id}",
                )
            else:
                batch.timer_task = asyncio.create_task(
                    self._wait_and_flush(key, clamped_delay),
                    name=f"debounce-{item.platform}-{item.sender_id}",
                )

        if flush_immediately:
            logger.info("Fast-tracking debounced batch for %s (size/medical priority)", key)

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
        await self._invoke_serialized(key, batch.contact_id, merged_item, len(batch.messages))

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

    def active_lock_count(self) -> int:
        return len(self._contact_locks)
