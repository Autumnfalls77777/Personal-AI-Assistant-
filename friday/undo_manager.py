"""
friday/undo_manager.py

Tracks reversible operations performed by Friday's executor.
Each executed action pushes an UndoRecord here.
Saying "undo" reverses the entire last command batch in LIFO order.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable, List, Optional


@dataclass
class UndoRecord:
    """
    One reversible step.

    description : shown to the user when undoing
    undo_fn     : async (or sync) callable that reverses the action,
                  or None if the action cannot be undone
    batch_id    : groups records from one voice command so they undo together
    """
    description: str
    undo_fn: Optional[Callable[[], Awaitable[str] | str]] = None
    batch_id: Optional[str] = None


class UndoManager:
    MAX_HISTORY = 50

    def __init__(self) -> None:
        self._stack: List[UndoRecord] = []
        self._current_batch_id: Optional[str] = None

    # ------------------------------------------------------------------
    # Recording
    # ------------------------------------------------------------------

    def new_batch(self, batch_id: str) -> None:
        """Call before executing a multi-step command."""
        self._current_batch_id = batch_id

    def end_batch(self) -> None:
        self._current_batch_id = None

    def push(self, record: UndoRecord) -> None:
        """Push one undoable step onto the stack."""
        if record.batch_id is None:
            record.batch_id = self._current_batch_id
        self._stack.append(record)
        if len(self._stack) > self.MAX_HISTORY:
            self._stack.pop(0)

    # ------------------------------------------------------------------
    # Undoing
    # ------------------------------------------------------------------

    async def undo_last_batch(self) -> str:
        """
        Undo all records from the most recent batch in reverse order.
        Returns a human-readable summary string.
        """
        if not self._stack:
            return "There is nothing to undo, sir."

        last_batch = self._stack[-1].batch_id
        indices = [i for i, r in enumerate(self._stack) if r.batch_id == last_batch]
        records = [self._stack[i] for i in indices]

        done: List[str] = []
        failed: List[str] = []

        for record in reversed(records):
            if record.undo_fn is None:
                done.append(f"  • {record.description} — cannot be undone")
                continue
            try:
                ret = record.undo_fn()
                if asyncio.iscoroutine(ret):
                    ret = await ret
                done.append(f"  • Undid: {record.description}")
            except Exception as exc:
                failed.append(f"  • Could not undo {record.description}: {exc}")

        # Remove the undone records
        for i in sorted(indices, reverse=True):
            self._stack.pop(i)

        lines = done + failed
        summary = "\n".join(lines)
        if failed:
            return f"Partially undone sir:\n{summary}"
        return f"Done sir, undone:\n{summary}"

    def history_summary(self, limit: int = 10) -> str:
        if not self._stack:
            return "No recent actions to show."
        recent = self._stack[-limit:]
        lines = [f"  {i+1}. {r.description}" for i, r in enumerate(recent)]
        return "Recent actions:\n" + "\n".join(lines)


# Singleton used across the project
undo_manager = UndoManager()
