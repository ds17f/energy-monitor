"""Dated changes (events) from a JSON file. Read on each request, so edits show at once."""
import json
from datetime import date
from pathlib import Path


def load_events(path: Path | str) -> list[dict]:
    p = Path(path)
    if not p.is_file():
        return []
    raw = json.loads(p.read_text())
    items = raw["events"] if isinstance(raw, dict) else raw
    out, seen = [], set()
    for it in items:
        d = date.fromisoformat(it["date"]).isoformat()  # raises on a bad date
        kind = it.get("kind", "other")
        eid = it.get("id") or f"{d}-{kind}"
        if eid in seen:
            raise ValueError(f"duplicate event id: {eid}")
        seen.add(eid)
        out.append({
            "id": eid, "date": d, "label": it.get("label", eid), "kind": kind,
            "placeholder": bool(it.get("placeholder", False)), "note": it.get("note", ""),
        })
    out.sort(key=lambda e: e["date"])
    return out


def most_recent(events: list[dict], on_or_before: str | None):
    """Latest event on or before a date (the end of the data)."""
    if not on_or_before:
        return None
    past = [e for e in events if e["date"] <= on_or_before]
    return past[-1] if past else None
