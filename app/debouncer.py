"""Async per-contact message debouncer with FIFO flush serialization, anti-starvation batch cap & max-wait deadline, consecutive duplicate collapse, and medical fast-track."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from app import handoff
from app.processor import InboundMessage

logger = logging.getLogger("omni_ai_hub.debouncer")

FlushCallback = Callable[[int, InboundMessage, int], Awaitable[None]]

DEFAULT_MAX_BATCH_SIZE = 10
DEFAULT_MAX_WAIT_SECONDS = 15.0


@dataclass
class _PendingBatch:
    contact_id: int
    messages: list[InboundMessage] = field(default_factory=list)
    timer_task: asyncio.Task | None = None
    first_enqueued_at: float = field(default_factory=time.monotonic)


class MessageDebouncer:
    """Buffers rapid messages from the same customer and flushes them as one merged turn.

    Guarantees:
    - Strict per-contact FIFO serialization during flush (prevents concurrent out-of-order LLM replies).
    - Full concurrency across distinct contacts.
    - Anti-starvation max_batch_size cap AND max_wait_seconds deadline so continuous typing still flushes promptly.
    - Consecutive identical text deduplication (handles weak-network double-sends cleanly).
    - Immediate zero-delay fast-track for urgent medical/post-op messages.
    """

    def __init__(
        self,
        on_flush: FlushCallback,
        *,
        max_batch_size: int = DEFAULT_MAX_BATCH_SIZE,
        max_wait_seconds: float = DEFAULT_MAX_WAIT_SECONDS,
        fast_track_medical: bool = True,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self._on_flush = on_flush
        self._max_batch_size = max(1, int(max_batch_size))
        self._max_wait_seconds = max(0.0, float(max_wait_seconds))
        self._fast_track_medical = bool(fast_track_medical)
        self._clock = clock or time.monotonic
        self._batches: dict[tuple[str, str], _PendingBatch] = {}
        self._contact_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._lock = asyncio.Lock()
        self._total_enqueued = 0
        self._total_flushed_batches = 0
        self._total_merged_messages = 0
        self._fast_tracked_count = 0
        self._deduped_count = 0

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
                self._total_flushed_batches += 1
                self._total_merged_messages += merged_count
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
        self._total_enqueued += 1

        if clamped_delay <= 0.0:
            # If a pending batch exists (e.g., delay toggled to 0 mid-batch), flush it first to preserve FIFO order
            has_pending = False
            async with self._lock:
                pending = self._batches.get(key)
                if pending is not None:
                    if pending.timer_task and not pending.timer_task.done():
                        pending.timer_task.cancel()
                    has_pending = True
            if has_pending:
                await self._flush_key(key)
            await self._invoke_serialized(key, contact_id, item, 1)
            return

        flush_immediately = False
        now = self._clock()
        async with self._lock:
            batch = self._batches.get(key)
            if batch is None:
                batch = _PendingBatch(contact_id=contact_id, first_enqueued_at=now)
                self._batches[key] = batch
            batch.contact_id = contact_id
            batch.messages.append(item)

            if batch.timer_task and not batch.timer_task.done():
                batch.timer_task.cancel()

            elapsed = max(0.0, now - batch.first_enqueued_at)
            deadline_hit = self._max_wait_seconds > 0.0 and elapsed >= self._max_wait_seconds

            if len(batch.messages) >= self._max_batch_size or self._is_urgent_medical(item) or deadline_hit:
                flush_immediately = True
                self._fast_tracked_count += 1
                batch.timer_task = asyncio.create_task(
                    self._flush_key(key),
                    name=f"debounce-fast-{item.platform}-{item.sender_id}",
                )
            else:
                effective_delay = clamped_delay
                if self._max_wait_seconds > 0.0:
                    effective_delay = min(clamped_delay, max(0.0, self._max_wait_seconds - elapsed))
                batch.timer_task = asyncio.create_task(
                    self._wait_and_flush(key, effective_delay),
                    name=f"debounce-{item.platform}-{item.sender_id}",
                )

        if flush_immediately:
            logger.info("Fast-tracking debounced batch for %s (size/medical/deadline priority)", key)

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

        deduped_lines: list[str] = []
        prev_norm = ""
        for msg in batch.messages:
            cleaned = msg.text.strip()
            if not cleaned:
                continue
            norm = " ".join(cleaned.lower().split())
            if norm == prev_norm:
                self._deduped_count += 1
                continue
            deduped_lines.append(cleaned)
            prev_norm = norm

        merged_text = "\n".join(deduped_lines)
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

    def stats(self) -> dict[str, Any]:
        """Return a lightweight telemetry snapshot of debouncer activity."""
        return {
            "pending_batches": len(self._batches),
            "active_locks": len(self._contact_locks),
            "total_enqueued": self._total_enqueued,
            "total_flushed_batches": self._total_flushed_batches,
            "total_merged_messages": self._total_merged_messages,
            "fast_tracked_count": self._fast_tracked_count,
            "deduped_count": self._deduped_count,
        }
