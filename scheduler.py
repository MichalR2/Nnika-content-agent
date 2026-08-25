"""Rozhoduje, ktorej skupine je čas navrhnúť ďalší post (podľa frequency_days)."""
import json
from datetime import datetime, timezone
from pathlib import Path

import log_store

BASE_DIR = Path(__file__).resolve().parent
GROUPS_CONFIG_PATH = BASE_DIR / "groups_config.json"


def load_groups() -> list[dict]:
    return json.loads(GROUPS_CONFIG_PATH.read_text(encoding="utf-8"))["groups"]


def due_groups() -> list[dict]:
    now = datetime.now(timezone.utc)
    due = []
    for group in load_groups():
        last = log_store.last_sent_at(group["name"])
        if last is None or (now - last).days >= group["frequency_days"]:
            due.append(group)
    return due


def main() -> None:
    groups = due_groups()
    if not groups:
        print("Žiadna skupina nie je aktuálne na rade.")
        return
    for group in groups:
        print(f"Na rade: {group['name']} (frekvencia {group['frequency_days']} dní)")


if __name__ == "__main__":
    main()
