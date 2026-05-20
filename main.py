"""
main.py — Friday AI assistant entry point.

Routing order per command:
  1. Undo / history triggers           → executor.handle_undo()
  2. Mode activation (chill/study)     → functions.activate_mode()
  3. Simple deterministic local tools  → tools.route_local_intent()
  4. Simple time query                 → inline
  5. Complex / multi-step command      → executor.execute_plan()  ← NEW
  6. Conversational fallback           → brain.think()

A command is considered "complex" when it contains natural language that
implies multiple sequential actions (e.g. "open gmail AND write…", "call
dad on whatsapp", "compose a message to…", etc.).  The executor sends it to
Gemini which returns a JSON plan; Python runs each step and records undo info.

Say "undo" (or "undo that", "revert", "reverse that") to undo the last batch.
Say "show history" to hear recent actions.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from friday.brain import think
from friday.app_config import settings
from friday.reminders import reminder_manager
from friday.tools import route_local_intent
from friday.wake_word import wait_for_wake_word
from friday.executor import execute_plan, handle_undo, history_summary
from functions import activate_mode
from bella import speak, interrupt_flag
from listen import listen


# ── Complex-command detection ─────────────────────────────────────────────────
# These substrings in the user's lowercased text signal a multi-step command
# that should be routed to the Gemini planner instead of simple local tools.

_COMPLEX_TRIGGERS = (
    " and then ",
    " and open ",
    " and write ",
    " and send ",
    " and call ",
    " and launch ",
    " and close ",
    " and type ",
    " then ",
    " after that ",
    "write a",
    "write an",
    "compose",
    "draft",
    "send a message",
    "send an email",
    "call dad",
    "call mom",
    "call my",
    "whatsapp",
    "telegram",
    "type this",
    "paste this",
)


def _is_complex(text: str) -> bool:
    """Return True when the command looks like a multi-step automation task."""
    t = text.lower()
    return any(trigger in t for trigger in _COMPLEX_TRIGGERS)


# ── Undo / history triggers ───────────────────────────────────────────────────

_UNDO_PHRASES = {
    "undo",
    "undo that",
    "undo last",
    "undo last action",
    "revert",
    "revert that",
    "go back",
    "reverse that",
    "reverse last action",
    "that was wrong",
    "undo it",
}

_HISTORY_PHRASES = {
    "show history",
    "what did you do",
    "action history",
    "show action history",
    "recent actions",
    "what have you done",
}


# ── Main loop ─────────────────────────────────────────────────────────────────

async def main() -> None:
    print("Initializing Friday AI Assistant...")

    # Startup message depends on wake mode
    if settings.wake_word_enabled:
        wake_label = "/".join(settings.wake_words)
        if settings.wake_word_backend == "keyboard":
            print(
                f"Ready. Press Enter to talk. "
                f"(Wake word '{wake_label}' is not voice-active in keyboard mode.)"
            )
        elif settings.wake_word_backend == "voice":
            print(f"Ready. Say '{wake_label}' to wake Friday.")
        else:
            print(f"Ready. Passive wake mode active — listening for: {wake_label}")
    else:
        print("Ready. Direct voice command mode is active.")

    # Background reminder loop
    async def _notify_reminder(message: str) -> None:
        print("Friday:", message)
        await speak(message)

    reminder_task = asyncio.create_task(
        reminder_manager.reminder_loop(_notify_reminder)
    )

    while True:
        try:
            # ── Wake gate ─────────────────────────────────────────────────────
            wake_detected = await wait_for_wake_word()
            if not wake_detected:
                continue

            if settings.wake_word_enabled:
                greeting = settings.wake_greeting
                print("Friday:", greeting)
                await speak(greeting)

                # Optional reminder nudge after wake
                reminder_greeting = reminder_manager.wake_greeting()
                if reminder_greeting:
                    print("Friday:", reminder_greeting)
                    await speak(reminder_greeting)

            # ── Listen for command ────────────────────────────────────────────
            # STT runs in a worker thread so the event loop stays responsive.
            user: str = await asyncio.to_thread(listen)

            if not user:
                continue

            user_lower = user.strip().lower()
            reply: str = ""

            # ── 1. Undo ───────────────────────────────────────────────────────
            if user_lower in _UNDO_PHRASES:
                reply = await handle_undo()

            # ── 2. History ────────────────────────────────────────────────────
            elif user_lower in _HISTORY_PHRASES:
                reply = history_summary()

            # ── 3. Mode activation (chill mode, study mode, …) ───────────────
            elif (mode_result := activate_mode(user))[0]:
                reply = mode_result[1]

            # ── 4. Simple deterministic local tools ───────────────────────────
            elif tool_response := await route_local_intent(user):
                reply = tool_response

            # ── 5. Simple real-time queries ───────────────────────────────────
            elif "what time is it" in user_lower or "current time" in user_lower:
                reply = f"It's currently {datetime.now().strftime('%I:%M %p')}."

            # ── 6. Complex / multi-step → Gemini executor ────────────────────
            elif _is_complex(user):
                # speak_fn lets the executor speak mid-plan prompts aloud
                reply = await execute_plan(user, speak_fn=speak)

            # ── 7. Conversational fallback → Gemini reasoning ─────────────────
            else:
                reply = await think(user)

            # ── Speak the reply ───────────────────────────────────────────────
            if reply:
                print("Friday:", reply)
                await speak(reply)

            if interrupt_flag.is_set():
                print("Interrupted. Ready for next command.")
                continue

        except asyncio.CancelledError:
            break
        except Exception as exc:
            print(f"[ERROR] Main loop: {exc}")
            await asyncio.sleep(1)

    reminder_task.cancel()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nShutting down Friday...")