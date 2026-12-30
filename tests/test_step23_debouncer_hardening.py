"""Tests for Step 23: MessageDebouncer FIFO serialization, anti-starvation batch cap, and urgent medical fast-track."""

from __future__ import annotations

import asyncio

from app.debouncer import MessageDebouncer
from app.processor import InboundMessage


def _msg(sender: str, text: str, idx: int, platform: str = "whatsapp") -> InboundMessage:
    return InboundMessage(
        platform=platform,
        sender_id=sender,
        sender_name=f"User {sender}",
        external_msg_id=f"wamid.{sender}.{idx}",
        text=text,
    )


def test_debouncer_serializes_same_contact_flushes_and_prunes_locks() -> None:
    events: list[str] = []

    async def slow_flush(contact_id: int, item: InboundMessage, count: int) -> None:
        events.append(f"start:{item.text}")
        await asyncio.sleep(0.06)
        events.append(f"end:{item.text}")

    async def _run() -> None:
        debouncer = MessageDebouncer(on_flush=slow_flush)
        # First turn flushes quickly, second turn arrives while first is still inside slow_flush
        await debouncer.enqueue(1, _msg("8801700000001", "turn1", 1), delay_seconds=0.01)
        await asyncio.sleep(0.025)
        await debouncer.enqueue(1, _msg("8801700000001", "turn2", 2), delay_seconds=0.01)
        await asyncio.sleep(0.2)

        assert events == ["start:turn1", "end:turn1", "start:turn2", "end:turn2"]
        assert debouncer.pending_count() == 0
        assert debouncer.active_lock_count() == 0

    asyncio.run(_run())


def test_debouncer_runs_distinct_contacts_concurrently() -> None:
    active = {"now": 0, "peak": 0}

    async def concurrent_flush(contact_id: int, item: InboundMessage, count: int) -> None:
        active["now"] += 1
        active["peak"] = max(active["peak"], active["now"])
        await asyncio.sleep(0.05)
        active["now"] -= 1

    async def _run() -> None:
        debouncer = MessageDebouncer(on_flush=concurrent_flush)
        await debouncer.enqueue(1, _msg("8801700000001", "hi", 1), delay_seconds=0.01)
        await debouncer.enqueue(2, _msg("8801700000002", "hello", 2), delay_seconds=0.01)
        await asyncio.sleep(0.15)
        assert active["peak"] == 2
        assert debouncer.active_lock_count() == 0

    asyncio.run(_run())


def test_debouncer_flushes_immediately_on_max_batch_size() -> None:
    flushed: list[tuple[str, int]] = []

    async def on_flush(contact_id: int, item: InboundMessage, count: int) -> None:
        flushed.append((item.text, count))

    async def _run() -> None:
        debouncer = MessageDebouncer(on_flush=on_flush, max_batch_size=3)
        # Long 5-second delay should NOT block once batch hits max_batch_size=3
        await debouncer.enqueue(1, _msg("8801711111111", "msg1", 1), delay_seconds=5.0)
        await debouncer.enqueue(1, _msg("8801711111111", "msg2", 2), delay_seconds=5.0)
        assert len(flushed) == 0
        await debouncer.enqueue(1, _msg("8801711111111", "msg3", 3), delay_seconds=5.0)
        await asyncio.sleep(0.03)
        assert flushed == [("msg1\nmsg2\nmsg3", 3)]
        assert debouncer.pending_count() == 0

    asyncio.run(_run())


def test_debouncer_fast_tracks_urgent_medical_messages() -> None:
    flushed: list[tuple[str, int]] = []

    async def on_flush(contact_id: int, item: InboundMessage, count: int) -> None:
        flushed.append((item.text, count))

    async def _run() -> None:
        debouncer = MessageDebouncer(on_flush=on_flush, fast_track_medical=True)
        # Normal first message buffered for 10s, followed immediately by urgent post-op bleeding message
        await debouncer.enqueue(1, _msg("8801811111111", "আসসালামু আলাইকুম", 1), delay_seconds=10.0)
        assert len(flushed) == 0
        await debouncer.enqueue(1, _msg("8801811111111", "রক্ত পড়ছে, দ্রুত সাহায্য করুন!", 2), delay_seconds=10.0)
        await asyncio.sleep(0.03)
        assert len(flushed) == 1
        assert flushed[0][1] == 2
        assert "রক্ত পড়ছে" in flushed[0][0]
        assert debouncer.pending_count() == 0

    asyncio.run(_run())
