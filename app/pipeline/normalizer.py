from __future__ import annotations

from typing import Any


def normalize_record(platform: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Normalize parser payload to the shared transaction model shape."""
    return {
        "platform": platform,
        "external_id": payload.get("external_id"),
        "occurred_at": payload.get("occurred_at"),
        "amount": payload.get("amount"),
        "merchant": payload.get("merchant"),
        "item_desc": payload.get("item_desc"),
        "category": payload.get("category"),
        "raw_payload": payload,
    }
