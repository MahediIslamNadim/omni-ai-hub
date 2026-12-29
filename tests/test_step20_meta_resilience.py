"""Tests for Step 20: Meta Graph API retry resilience (429/5xx/timeouts) and SSRF-hardened media downloads."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from app.meta_client import (
    download_messenger_media,
    download_whatsapp_media,
    reply_to_facebook_comment,
    send_messenger_private_reply,
    send_messenger_text,
    send_whatsapp_text,
    validate_media_url,
)


def test_send_whatsapp_text_retries_429_and_503_then_succeeds() -> None:
    attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        if attempts["count"] == 1:
            return httpx.Response(429, headers={"Retry-After": "0"}, text="rate limited")
        if attempts["count"] == 2:
            return httpx.Response(503, text="temporarily unavailable")
        return httpx.Response(200, json={"messages": [{"id": "wamid.retry.ok"}]})

    async def _run() -> list[str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await send_whatsapp_text(
                phone_number_id="123456",
                access_token="WA_TOKEN",
                recipient_phone="8801711000000",
                text="ওয়ালাইকুমুস সালাম!",
                http_client=client,
                max_retries=2,
                base_delay=0.0,
            )

    ids = asyncio.run(_run())
    assert ids == ["wamid.retry.ok"]
    assert attempts["count"] == 3


def test_send_messenger_text_recovers_from_timeout_and_fails_fast_on_401() -> None:
    timeout_attempts = {"count": 0}

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        timeout_attempts["count"] += 1
        if timeout_attempts["count"] == 1:
            raise httpx.ReadTimeout("simulated timeout")
        return httpx.Response(200, json={"message_id": "m_mid_recovered"})

    auth_attempts = {"count": 0}

    def auth_error_handler(request: httpx.Request) -> httpx.Response:
        auth_attempts["count"] += 1
        return httpx.Response(401, text="Invalid OAuth access token")

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(timeout_handler)) as c1:
            ids = await send_messenger_text(
                page_access_token="FB_TOKEN",
                recipient_psid="999001",
                text="জি ভাই, প্রতিদিন সকাল ৯টা–রাত ৯টা খোলা।",
                http_client=c1,
                max_retries=2,
                base_delay=0.0,
            )
            assert ids == ["m_mid_recovered"]
            assert timeout_attempts["count"] == 2

        async with httpx.AsyncClient(transport=httpx.MockTransport(auth_error_handler)) as c2:
            with pytest.raises(RuntimeError, match="Messenger API 401"):
                await send_messenger_text(
                    page_access_token="BAD_TOKEN",
                    recipient_psid="999001",
                    text="test",
                    http_client=c2,
                    max_retries=2,
                    base_delay=0.0,
                )
            assert auth_attempts["count"] == 1

    asyncio.run(_run())


def test_comment_reply_and_private_reply_retry_on_502() -> None:
    c_attempts = {"count": 0}
    dm_attempts = {"count": 0}

    def c_handler(request: httpx.Request) -> httpx.Response:
        c_attempts["count"] += 1
        if c_attempts["count"] == 1:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"id": "comment_reply_20"})

    def dm_handler(request: httpx.Request) -> httpx.Response:
        dm_attempts["count"] += 1
        if dm_attempts["count"] == 1:
            return httpx.Response(502, text="bad gateway")
        return httpx.Response(200, json={"message_id": "private_dm_20"})

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(c_handler)) as c1:
            rid = await reply_to_facebook_comment(
                comment_id="c_123",
                page_access_token="FB_TOKEN",
                message="ইনবক্স চেক করুন ভাই!",
                http_client=c1,
                max_retries=2,
                base_delay=0.0,
            )
            assert rid == "comment_reply_20"
            assert c_attempts["count"] == 2

        async with httpx.AsyncClient(transport=httpx.MockTransport(dm_handler)) as c2:
            mid = await send_messenger_private_reply(
                page_id="page_1",
                comment_id="c_123",
                page_access_token="FB_TOKEN",
                text="আসসালামু আলাইকুম! বিস্তারিত পাঠানো হলো।",
                http_client=c2,
                max_retries=2,
                base_delay=0.0,
            )
            assert mid == "private_dm_20"
            assert dm_attempts["count"] == 2

    asyncio.run(_run())


def test_whatsapp_media_download_retries_transient_503() -> None:
    bin_attempts = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if "graph.facebook.com" in str(request.url):
            return httpx.Response(
                200,
                json={"url": "https://lookaside.fbsbx.com/wa_media/retry_1", "mime_type": "audio/ogg", "file_size": 10},
            )
        bin_attempts["count"] += 1
        if bin_attempts["count"] == 1:
            return httpx.Response(503, text="upstream busy")
        return httpx.Response(200, content=b"OGG_AUDIO!", headers={"content-type": "audio/ogg"})

    async def _run() -> tuple[bytes, str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await download_whatsapp_media(
                media_id="retry_1",
                access_token="WA_TOKEN",
                http_client=client,
                max_retries=2,
                base_delay=0.0,
            )

    data, mime = asyncio.run(_run())
    assert data == b"OGG_AUDIO!"
    assert mime == "audio/ogg"
    assert bin_attempts["count"] == 2


@pytest.mark.parametrize(
    "good_url",
    [
        "https://lookaside.fbsbx.com/whatsapp_business/attachments/?mid=123",
        "https://cdn.fbsbx.com/v/t59.3654-21/voice.mp4",
        "https://scontent.fdac14-1.fna.fbcdn.net/v/t1.15752-9/photo.jpg",
        "https://mmg.whatsapp.net/d/f/media.enc",
    ],
)
def test_validate_media_url_accepts_official_meta_hosts(good_url: str) -> None:
    assert validate_media_url(good_url) == good_url


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://cdn.fbsbx.com/file.jpg",
        "https://127.0.0.1/admin",
        "https://169.254.169.254/latest/meta-data/",
        "https://192.168.1.10/internal.png",
        "https://localhost/secret.ogg",
        "https://evil.example.com/payload.jpg",
        "https://fbsbx.com.evil.com/spoof.jpg",
    ],
)
def test_download_messenger_media_blocks_ssrf_and_untrusted_hosts(bad_url: str) -> None:
    called = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        called["count"] += 1
        return httpx.Response(200, content=b"should-never-fetch")

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(ValueError):
                await download_messenger_media(media_url=bad_url, http_client=client, base_delay=0.0)

    asyncio.run(_run())
    assert called["count"] == 0
