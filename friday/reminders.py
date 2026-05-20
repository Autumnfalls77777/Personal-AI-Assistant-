"""Persistent task and reminder management for Friday."""

from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import List, Optional
from uuid import uuid4

from friday.app_config import settings
from friday.observability import logger


REMINDER_FILE = Path("friday/reminders.json")
WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}


@dataclass
class Reminder:
    id: str
    title: str
    description: str = ""
    due_datetime: str = ""
    created_at: str = field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    reminder_offsets: List[int] = field(default_factory=lambda: [0])
    priority: str = "normal"
    recurrence: Optional[str] = None
    completed: bool = False
    tags: List[str] = field(default_factory=list)
    last_notified_at: Optional[str] = None


class ReminderManager:
    """Stores reminders and produces low-spam proactive notices."""

    def __init__(self, path: Path = REMINDER_FILE) -> None:
        self.path = path
        self.reminders: List[Reminder] = []
        self.last_greeting_date: Optional[str] = None
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            self.save()
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            self.reminders = [Reminder(**item) for item in raw.get("reminders", [])]
            self.last_greeting_date = raw.get("last_greeting_date")
        except (json.JSONDecodeError, TypeError):
            logger.warning("Reminder file unreadable; starting with empty reminders.")
            self.reminders = []

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_greeting_date": self.last_greeting_date,
            "reminders": [asdict(reminder) for reminder in self.reminders],
        }
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def add(self, reminder: Reminder) -> Reminder:
        self.reminders.append(reminder)
        self.save()
        return reminder

    def complete(self, reminder_id: str) -> bool:
        for reminder in self.reminders:
            if reminder.id == reminder_id:
                reminder.completed = True
                self.save()
                return True
        return False

    def pending(self) -> List[Reminder]:
        return [reminder for reminder in self.reminders if not reminder.completed]

    def due_and_upcoming(self, hours: int = 24) -> List[Reminder]:
        now = datetime.now()
        end = now + timedelta(hours=hours)
        items = []
        for reminder in self.pending():
            due = _parse_iso(reminder.due_datetime)
            if due and due <= end:
                items.append(reminder)
        return sorted(items, key=lambda item: item.due_datetime)

    def wake_greeting(self) -> Optional[str]:
        """Return at most one relevant reminder greeting per day."""
        today = datetime.now().date().isoformat()
        if self.last_greeting_date == today:
            return None

        upcoming = self.due_and_upcoming(hours=36)
        overdue = [item for item in self.pending() if _parse_iso(item.due_datetime) and _parse_iso(item.due_datetime) < datetime.now()]
        if not upcoming and not overdue:
            return None

        self.last_greeting_date = today
        self.save()

        if overdue:
            return f"You still have {len(overdue)} overdue task{'s' if len(overdue) != 1 else ''}."
        first = upcoming[0]
        due = _parse_iso(first.due_datetime)
        if due and due.date() == (datetime.now().date() + timedelta(days=1)):
            return f"You have {first.title} tomorrow."
        return f"You have {len(upcoming)} upcoming task{'s' if len(upcoming) != 1 else ''}."

    async def reminder_loop(self, notify) -> None:
        """Background low-CPU reminder checker. notify is an async callback."""
        while True:
            await asyncio.sleep(settings.reminder_check_interval_seconds)
            for reminder in self.due_and_upcoming(hours=0):
                if self._already_notified_recently(reminder):
                    continue
                reminder.last_notified_at = datetime.now().isoformat(timespec="seconds")
                self.save()
                await notify(f"Reminder: {reminder.title}")

    def _already_notified_recently(self, reminder: Reminder) -> bool:
        last = _parse_iso(reminder.last_notified_at or "")
        return bool(last and datetime.now() - last < timedelta(hours=6))


def parse_reminder(text: str) -> Optional[Reminder]:
    """Parse common reminder/task phrases locally."""
    lower = text.lower().strip()
    if not any(marker in lower for marker in ["remind me", "i have", "exam", "task", "todo"]):
        return None

    due = _extract_due_datetime(lower)
    if not due:
        return None

    title = _extract_title(text)
    tags = []
    if "exam" in lower:
        tags.append("exam")
    if "study" in lower:
        tags.append("study")

    return Reminder(
        id=str(uuid4()),
        title=title,
        description=text.strip(),
        due_datetime=due.isoformat(timespec="seconds"),
        priority="high" if "exam" in lower or "important" in lower else "normal",
        reminder_offsets=[1440, 60, 0] if "exam" in lower else [60, 0],
        tags=tags,
    )


def _extract_due_datetime(lower: str) -> Optional[datetime]:
    now = datetime.now()
    due = None

    match = re.search(r"\bin (\d+) days?\b", lower)
    if match:
        due = now + timedelta(days=int(match.group(1)))

    if "tomorrow" in lower:
        due = now + timedelta(days=1)

    for name, index in WEEKDAYS.items():
        if re.search(rf"\bon {name}\b|\b{name}\b", lower):
            days_ahead = (index - now.weekday()) % 7
            days_ahead = 7 if days_ahead == 0 else days_ahead
            due = now + timedelta(days=days_ahead)
            break

    if due is None:
        return None

    time_match = re.search(r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", lower)
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0)
        meridiem = time_match.group(3)
        if meridiem == "pm" and hour < 12:
            hour += 12
        if meridiem == "am" and hour == 12:
            hour = 0
        due = due.replace(hour=hour, minute=minute, second=0, microsecond=0)
    else:
        due = due.replace(hour=9, minute=0, second=0, microsecond=0)
    return due


def _extract_title(text: str) -> str:
    title = re.sub(r"(?i)^.*?\b(to|about)\b", "", text).strip()
    title = re.sub(r"(?i)\b(in \d+ days?|tomorrow|on monday|on tuesday|on wednesday|on thursday|on friday|on saturday|on sunday|at \d{1,2}(:\d{2})?\s*(am|pm)?)\b", "", title)
    title = " ".join(title.split())
    return title.strip(" .,-") or text.strip()


def _parse_iso(value: str) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


reminder_manager = ReminderManager()
