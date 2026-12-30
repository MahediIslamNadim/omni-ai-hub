"""Rich Media & Verified Location Auto-Reply Engine (v2.0).

Detects customer requests for clinic/shop location, Google Maps directions, or
service/device photos & videos and enriches the AI reply with verified links/cards
without relying on the LLM to memorize URLs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app import database as _db_mod

_db_mod.DEFAULT_SETTINGS.setdefault("clinic_address", "কাটখাল বাজার, মিঠামইন, কিশোরগঞ্জ")
_db_mod.DEFAULT_SETTINGS.setdefault("clinic_maps_url", "")
_db_mod.DEFAULT_SETTINGS.setdefault("rich_reply_photo_url", "")
_db_mod.DEFAULT_SETTINGS.setdefault("rich_reply_video_url", "")

_LOCATION_TRIGGERS = (
    "লোকেশন", "ঠিকানা", "কোথায়", "কোথায়", "কীভাবে আসবো", "কিভাবে আসবো", "কীভাবে যাবো", "ম্যাপ",
    "location", "address", "google map", "maps", "direction", "kothay", "thikana", "kivabe asbo",
)

_MEDIA_TRIGGERS = (
    "ছবি দেন", "ছবি দেখান", "পিক দেন", "ভিডিও", "ডিভাইস দেখতে কেমন", "ডিভাইসের ছবি", "রিং দেখতে কেমন",
    "photo", "picture", "pic", "image", "video", "sample", "catalog",
)


@dataclass
class RichMediaAugmentation:
    appended_lines: list[str] = field(default_factory=list)
    triggered_intents: list[str] = field(default_factory=list)


def build_rich_media_augmentation(
    *,
    user_message: str,
    reply_text: str,
    settings: dict[str, str],
) -> RichMediaAugmentation:
    """Detect location/photo/video intent and build verified rich-info additions."""
    low_msg = (user_message or "").lower()
    low_reply = (reply_text or "").lower()
    appended: list[str] = []
    intents: list[str] = []

    # 1. Verified Location & Google Maps Pin
    if any(t in low_msg for t in _LOCATION_TRIGGERS):
        maps_url = (settings.get("clinic_maps_url") or settings.get("business_maps_url") or "").strip()
        address = (settings.get("clinic_address") or settings.get("business_address") or "").strip()
        if maps_url and maps_url.lower() not in low_reply:
            intents.append("location_map")
            if address and address.lower() not in low_reply:
                appended.append(f"ঠিকানা: {address}")
            appended.append(f"Google Maps লোকেশন: {maps_url}")
        elif address and address.lower() not in low_reply:
            intents.append("location_address")
            appended.append(f"ঠিকানা: {address}")

    # 2. Verified Service/Device Photo or Intro Video
    if any(t in low_msg for t in _MEDIA_TRIGGERS):
        photo_url = (settings.get("rich_reply_photo_url") or settings.get("clinic_photo_url") or "").strip()
        video_url = (settings.get("rich_reply_video_url") or settings.get("clinic_video_url") or "").strip()
        if photo_url and photo_url.lower() not in low_reply:
            intents.append("photo_link")
            appended.append(f"ছবি / ক্যাটালগ দেখুন: {photo_url}")
        if video_url and video_url.lower() not in low_reply:
            intents.append("video_link")
            appended.append(f"বিস্তারিত ভিডিও: {video_url}")

    return RichMediaAugmentation(appended_lines=appended, triggered_intents=intents)


def apply_rich_media_to_reply(
    *,
    user_message: str,
    reply_text: str,
    settings: dict[str, str],
) -> tuple[str, list[str]]:
    """Append verified location/media lines to an AI reply when triggered."""
    aug = build_rich_media_augmentation(
        user_message=user_message,
        reply_text=reply_text,
        settings=settings,
    )
    if not aug.appended_lines:
        return reply_text, []
    enriched = f"{reply_text.rstrip()}\n\n" + "\n".join(aug.appended_lines)
    return enriched, aug.triggered_intents
