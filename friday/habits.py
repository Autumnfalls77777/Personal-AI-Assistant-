"""Lightweight user habit and preference learning."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Optional


HABITS_FILE = Path("friday/habits.json")


class HabitTracker:
    """Tracks command patterns locally without sending behavior data anywhere."""

    def __init__(self) -> None:
        self.data = {"commands": [], "app_counts": {}, "site_counts": {}}
        self.load()

    def load(self) -> None:
        if not HABITS_FILE.exists():
            self.save()
            return
        try:
            self.data = json.loads(HABITS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            self.data = {"commands": [], "app_counts": {}, "site_counts": {}}

    def save(self) -> None:
        HABITS_FILE.parent.mkdir(parents=True, exist_ok=True)
        HABITS_FILE.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def record(self, action: str, target: str) -> None:
        now = datetime.now()
        self.data.setdefault("commands", []).append(
            {"action": action, "target": target, "hour": now.hour, "created_at": now.isoformat(timespec="seconds")}
        )
        self.data["commands"] = self.data["commands"][-500:]
        key = "app_counts" if action == "open_app" else "site_counts" if action == "open_website" else ""
        if key:
            counts = self.data.setdefault(key, {})
            counts[target] = int(counts.get(target, 0)) + 1
        self.save()

    def common_target_for_hour(self, action: str, hour: Optional[int] = None) -> Optional[str]:
        hour = datetime.now().hour if hour is None else hour
        matches = [
            item["target"] for item in self.data.get("commands", [])
            if item.get("action") == action and abs(int(item.get("hour", hour)) - hour) <= 1
        ]
        if not matches:
            return None
        return Counter(matches).most_common(1)[0][0]


habit_tracker = HabitTracker()
