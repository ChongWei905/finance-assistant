from __future__ import annotations

from typing import Any


# TODO: replace with SQL-based upsert when parser pipeline is wired.
def dedupe_key(record: dict[str, Any]) -> tuple[Any, ...]:
    if record.get("external_id"):
        return (record.get("platform"), record.get("external_id"))
    return (
        record.get("platform"),
        record.get("occurred_at"),
        record.get("amount"),
        record.get("merchant"),
    )
