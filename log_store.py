"""Čítanie/zápis histórie draftov do log.jsonl. Zdieľané medzi bot.py a scheduler.py."""
import json
from datetime import datetime
from pathlib import Path

LOG_PATH = Path(__file__).resolve().parent / "log.jsonl"


def append(entry: dict) -> None:
    with LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_all() -> list[dict]:
    if not LOG_PATH.exists():
        return []
    lines = LOG_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def update_status(entry_id: str, status: str) -> dict | None:
    entries = read_all()
    updated = None
    for entry in entries:
        if entry.get("id") == entry_id:
            entry["status"] = status
            entry["status_at"] = datetime.now().astimezone().isoformat()
            updated = entry
    if updated is not None:
        with LOG_PATH.open("w", encoding="utf-8") as f:
            for entry in entries:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    return updated


def used_slugs_for_group(group_name: str) -> set[str]:
    return {e["slug"] for e in read_all() if e.get("group") == group_name}


def last_sent_at(group_name: str) -> datetime | None:
    timestamps = [e["timestamp"] for e in read_all() if e.get("group") == group_name]
    if not timestamps:
        return None
    return max(datetime.fromisoformat(t) for t in timestamps)
