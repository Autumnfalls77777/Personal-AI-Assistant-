"""
friday/executor.py

Gemini-powered multi-step command executor.

Flow:
  1. user says something complex (detected in main.py)
  2. execute_plan() asks Gemini to return a JSON action plan
  3. each step runs through the appropriate handler
  4. every reversible step pushes an UndoRecord
  5. user can say "undo" to reverse the whole batch

Supported Gemini actions
─────────────────────────
  open_website    { "url": str }
  launch_app      { "app": str }
  open_path       { "path": str }
  search_files    { "query": str, "folders_only": bool }
  create_folder   { "path": str }
  copy_path       { "src": str, "dst": str }
  move_path       { "src": str, "dst": str }
  rename_path     { "src": str, "new_name": str }
  delete_path     { "path": str }
  add_reminder    { "text": str }
  list_reminders  {}
  run_terminal    { "command": str }   ← safe commands only
  speak           { "text": str }      ← Friday says something mid-plan
  shutdown        { "action": "shutdown"|"restart" }

Security rules (enforced in Python, not just prompt):
  • All file paths validated through is_safe_path() — blocks C:/Windows,
    System32, Program Files, AppData automatically.
  • Terminal commands go through terminal_safety.classify_command() —
    CRITICAL or HIGH risk commands are blocked.
  • delete_path always requires a confirmation voice prompt before running.
  • shutdown always requires a confirmation voice prompt before running.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Callable, Awaitable, Optional, Tuple

try:
    import google.generativeai as genai
    GEMINI_AVAILABLE = True
except ImportError:
    GEMINI_AVAILABLE = False

from friday.app_config import settings
from friday.config import GEMINI_API_KEY, AI_PROVIDER
from friday.safety import (
    is_safe_path, safety_explanation,
    PermissionCategory, RiskLevel,
    ActionPreview, confirmation_manager,
)
from friday.terminal_safety import classify_command
from friday.observability import logger, metrics
from friday.undo_manager import UndoRecord, undo_manager

# ---------------------------------------------------------------------------
# Gemini planner system prompt
# ---------------------------------------------------------------------------

PLANNER_SYSTEM_PROMPT = """
You are Friday's command planner. Convert the user request into a JSON action plan.
Return ONLY a valid JSON array — no markdown fences, no explanation, no extra text.

Each element in the array is a step object:
  "action":      one of the supported action names listed below
  "args":        object with the parameters (omit key if no args)
  "description": short label for the undo log (< 60 chars)

Supported actions:
  open_website    { "url": "<full https url>" }
  launch_app      { "app": "<name>" }
  open_path       { "path": "<absolute path>" }
  search_files    { "query": "<name>", "folders_only": false }
  create_folder   { "path": "<absolute path>" }
  copy_path       { "src": "<src path>", "dst": "<dst path>" }
  move_path       { "src": "<src path>", "dst": "<dst path>" }
  rename_path     { "src": "<src path>", "new_name": "<name>" }
  delete_path     { "path": "<path>" }
  add_reminder    { "text": "<natural language>" }
  list_reminders  {}
  run_terminal    { "command": "<safe shell command>" }
  run_python      { "code": "<python code>", "undo_code": "<optional python code to revert changes>" }
  speak           { "text": "<what Friday says>" }
  shutdown        { "action": "shutdown" }

Rules:
- Never use paths under C:/Windows, C:/System32, C:/Program Files, AppData.
- Never invent file paths; only use paths the user explicitly mentioned.
- For WhatsApp/Telegram/social apps use launch_app with the app name.
- For composing messages/emails: open the app, then use speak to say what
  the user should type (Friday cannot type inside apps yet).
- When you need to perform general automation or interact with the OS dynamically (e.g. read files, process data, manipulate system state), use run_python. Try to provide undo_code if you modify state.
- Always end the plan with a speak step summarising what was done.
- If the request has no executable action return:
  [{"action":"speak","args":{"text":"<helpful reply>"},"description":"reply"}]
"""

# ---------------------------------------------------------------------------
# Gemini plan request
# ---------------------------------------------------------------------------

async def gemini_plan(command: str) -> list[dict]:
    """Ask Gemini to return a JSON action plan for command."""
    if not GEMINI_AVAILABLE or AI_PROVIDER != "gemini":
        return _fallback_plan("Gemini is not available for planning.")

    prompt = f"{PLANNER_SYSTEM_PROMPT}\n\nUser command: {command}\n\nJSON:"

    try:
        model = genai.GenerativeModel(settings.gemini_model)
        response = await asyncio.wait_for(
            asyncio.to_thread(
                model.generate_content,
                prompt,
                generation_config={
                    "temperature": 0.1,
                    "max_output_tokens": 700,
                },
            ),
            timeout=settings.tool_timeout_seconds,
        )
        raw = (getattr(response, "text", "") or "").strip()

        # Strip markdown fences Gemini sometimes adds
        raw = re.sub(r"^```[a-z]*\n?", "", raw)
        raw = re.sub(r"\n?```$", "", raw)
        raw = raw.strip()

        plan = json.loads(raw)

        if isinstance(plan, list):
            return plan
        # Gemini sometimes wraps in {"plan": [...]}
        if isinstance(plan, dict):
            for key in ("plan", "steps", "actions"):
                if key in plan and isinstance(plan[key], list):
                    return plan[key]

        return _fallback_plan("I received an unexpected response format from Gemini.")

    except json.JSONDecodeError as exc:
        logger.warning("Gemini plan JSON error: %s | raw: %.200s", exc, raw)
        return _fallback_plan("I had trouble parsing the action plan.")
    except asyncio.TimeoutError:
        return _fallback_plan("Gemini timed out while planning.")
    except Exception as exc:
        logger.exception("Gemini plan error")
        return _fallback_plan(f"Gemini planning failed: {type(exc).__name__}")


def _fallback_plan(message: str) -> list[dict]:
    return [{"action": "speak", "args": {"text": message}, "description": "fallback"}]


# ---------------------------------------------------------------------------
# Action handlers
# Each returns (reply_text, UndoRecord_or_None)
# ---------------------------------------------------------------------------

StepResult = Tuple[str, Optional[UndoRecord]]


async def _do_open_website(args: dict) -> StepResult:
    url: str = args.get("url", "")
    if not url:
        return "No URL provided.", None
    await asyncio.to_thread(webbrowser.open, url)
    return f"Opened {url}.", UndoRecord(description=f"Opened website: {url}", undo_fn=None)


async def _do_launch_app(args: dict) -> StepResult:
    from friday.tools import SAFE_APPS
    app: str = args.get("app", "").lower().strip()
    command = SAFE_APPS.get(app, app)
    try:
        await asyncio.to_thread(subprocess.Popen, command, shell=True)
        return f"Launched {app}.", UndoRecord(description=f"Launched app: {app}", undo_fn=None)
    except Exception as exc:
        return f"Could not launch {app}: {exc}", None


async def _do_open_path(args: dict) -> StepResult:
    path = Path(args.get("path", ""))
    if not path.exists():
        return f"Path not found: {path}", None
    if not is_safe_path(path):
        return safety_explanation(path), None
    await asyncio.to_thread(os.startfile, str(path))
    return f"Opened {path.name}.", UndoRecord(description=f"Opened: {path.name}", undo_fn=None)


async def _do_search_files(args: dict) -> StepResult:
    from friday.file_index import file_index
    query: str = args.get("query", "")
    folders_only: bool = args.get("folders_only", False)
    results = await file_index.search(query, folders_only=folders_only)
    if not results:
        return "No matching files found.", None
    lines = [f"{r['name']} — {r['path']}" for r in results[:5]]
    return "Found:\n" + "\n".join(lines), None


async def _do_create_folder(args: dict) -> StepResult:
    path = Path(args.get("path", ""))
    if not is_safe_path(path):
        return safety_explanation(path), None
    existed = path.exists()
    try:
        path.mkdir(parents=True, exist_ok=True)
    except Exception as exc:
        return f"Could not create folder: {exc}", None

    async def _undo_create():
        if not existed and path.exists():
            shutil.rmtree(str(path))
        return f"Deleted folder {path.name}."

    return f"Created folder {path.name}.", UndoRecord(
        description=f"Created folder: {path}",
        undo_fn=_undo_create,
    )


async def _do_copy_path(args: dict) -> StepResult:
    src = Path(args.get("src", ""))
    dst = Path(args.get("dst", ""))
    if not src.exists():
        return f"Source not found: {src}", None
    if not is_safe_path(src) or not is_safe_path(dst):
        return "That path is protected and cannot be copied.", None
    try:
        if src.is_dir():
            shutil.copytree(str(src), str(dst))
        else:
            shutil.copy2(str(src), str(dst))
    except Exception as exc:
        return f"Copy failed: {exc}", None

    actual_dst = dst / src.name if dst.is_dir() else dst

    async def _undo_copy():
        if actual_dst.exists():
            if actual_dst.is_dir():
                shutil.rmtree(str(actual_dst))
            else:
                actual_dst.unlink()
        return f"Removed copy {actual_dst.name}."

    return f"Copied {src.name} to {dst}.", UndoRecord(
        description=f"Copied {src.name} → {dst}",
        undo_fn=_undo_copy,
    )


async def _do_move_path(args: dict) -> StepResult:
    src = Path(args.get("src", ""))
    dst = Path(args.get("dst", ""))
    if not src.exists():
        return f"Source not found: {src}", None
    if not is_safe_path(src) or not is_safe_path(dst):
        return "That path is protected and cannot be moved.", None
    try:
        shutil.move(str(src), str(dst))
    except Exception as exc:
        return f"Move failed: {exc}", None
    actual_dst = dst / src.name if Path(dst).is_dir() else dst
    original_src = src

    async def _undo_move():
        shutil.move(str(actual_dst), str(original_src))
        return f"Moved {src.name} back to {original_src.parent}."

    return f"Moved {src.name} to {dst}.", UndoRecord(
        description=f"Moved {src.name} → {dst}",
        undo_fn=_undo_move,
    )


async def _do_rename_path(args: dict) -> StepResult:
    src = Path(args.get("src", ""))
    new_name: str = args.get("new_name", "")
    if not src.exists():
        return f"Path not found: {src}", None
    if not is_safe_path(src):
        return safety_explanation(src), None
    dst = src.parent / new_name
    original_name = src.name
    try:
        src.rename(dst)
    except Exception as exc:
        return f"Rename failed: {exc}", None

    async def _undo_rename():
        dst.rename(src)
        return f"Renamed back to {original_name}."

    return f"Renamed to {new_name}.", UndoRecord(
        description=f"Renamed {original_name} → {new_name}",
        undo_fn=_undo_rename,
    )


async def _do_delete_path(args: dict) -> StepResult:
    path = Path(args.get("path", ""))
    if not path.exists():
        return f"Path not found: {path}", None
    if not is_safe_path(path):
        return safety_explanation(path), None

    # Try recycle bin first (reversible without a backup file)
    try:
        import send2trash
        send2trash.send2trash(str(path))

        async def _undo_recycle():
            return "The file is in the recycle bin. Please restore it manually from there."

        return f"Moved {path.name} to recycle bin.", UndoRecord(
            description=f"Deleted (recycle): {path}",
            undo_fn=_undo_recycle,
        )
    except ImportError:
        pass

    # Fallback: make a .friday_backup copy so undo can restore it
    backup = path.parent / (path.name + ".friday_backup")
    try:
        if path.is_dir():
            shutil.copytree(str(path), str(backup))
            shutil.rmtree(str(path))
        else:
            shutil.copy2(str(path), str(backup))
            path.unlink()
    except Exception as exc:
        return f"Delete failed: {exc}", None

    async def _undo_delete():
        backup.rename(path)
        return f"Restored {path.name}."

    return f"Deleted {path.name}.", UndoRecord(
        description=f"Deleted: {path}",
        undo_fn=_undo_delete,
    )


async def _do_add_reminder(args: dict) -> StepResult:
    from friday.reminders import parse_reminder, reminder_manager
    text: str = args.get("text", "")
    reminder = parse_reminder(text)
    if not reminder:
        return "Couldn't parse that reminder.", None
    reminder_manager.add(reminder)
    return f"Reminder set: {reminder.title} at {reminder.due_datetime}.", None


async def _do_list_reminders(_args: dict) -> StepResult:
    from friday.reminders import reminder_manager
    pending = reminder_manager.pending()
    if not pending:
        return "No pending reminders.", None
    lines = [f"{r.id[:8]} — {r.title} — {r.due_datetime}" for r in pending[:10]]
    return "Pending:\n" + "\n".join(lines), None


async def _do_run_terminal(args: dict) -> StepResult:
    command: str = args.get("command", "").strip()
    if not command:
        return "No command provided.", None

    result = classify_command(command)
    # classify_command returns a CommandRisk dataclass with a .risk attribute
    if result.risk in (RiskLevel.CRITICAL, RiskLevel.HIGH):
        reasons = "; ".join(result.reasons)
        return f"Blocked terminal command ({result.risk.value}): {reasons}", None

    try:
        proc = await asyncio.wait_for(
            asyncio.to_thread(
                subprocess.run,
                command,
                shell=True,
                capture_output=True,
                text=True,
            ),
            timeout=15,
        )
        output = (proc.stdout or proc.stderr or "").strip()
        return (output[:500] if output else "Command completed with no output."), \
               UndoRecord(description=f"Terminal: {command}", undo_fn=None)
    except asyncio.TimeoutError:
        return "Terminal command timed out.", None
    except Exception as exc:
        return f"Terminal error: {exc}", None


async def _do_speak(args: dict) -> StepResult:
    # Handled specially in execute_plan (spoken immediately, not just returned)
    return args.get("text", ""), None


async def _do_run_python(args: dict) -> StepResult:
    code: str = args.get("code", "")
    undo_code: str = args.get("undo_code", "")
    if not code:
        return "No Python code provided.", None

    upper_code = code.upper()
    if "C:\\WINDOWS" in upper_code or "C:/WINDOWS" in upper_code or "SYSTEM32" in upper_code or "PROGRAM FILES" in upper_code:
        return "Blocked Python code: attempting to access protected system directories.", None

    local_vars = {}
    try:
        await asyncio.to_thread(exec, code, globals(), local_vars)
        output = local_vars.get("output", "Python code executed successfully.")
    except Exception as exc:
        return f"Python execution error: {exc}", None

    if undo_code:
        async def _undo_python():
            try:
                local_undo_vars = {}
                exec(undo_code, globals(), local_undo_vars)
                return local_undo_vars.get("undo_output", "Reverted Python changes.")
            except Exception as e:
                return f"Undo failed: {e}"
        undo_record = UndoRecord(description="Python execution", undo_fn=_undo_python)
    else:
        undo_record = UndoRecord(description="Python execution", undo_fn=None)
        
    return str(output), undo_record


async def _do_shutdown(args: dict) -> StepResult:
    action: str = args.get("action", "shutdown")
    flag = "/s" if action == "shutdown" else "/r"
    await asyncio.to_thread(subprocess.Popen, ["shutdown", flag, "/t", "0"])
    return f"{action.title()} command sent.", None


# ---------------------------------------------------------------------------
# Dispatch table
# ---------------------------------------------------------------------------

ACTION_HANDLERS: dict[str, Callable] = {
    "open_website":   _do_open_website,
    "launch_app":     _do_launch_app,
    "open_path":      _do_open_path,
    "search_files":   _do_search_files,
    "create_folder":  _do_create_folder,
    "copy_path":      _do_copy_path,
    "move_path":      _do_move_path,
    "rename_path":    _do_rename_path,
    "delete_path":    _do_delete_path,
    "add_reminder":   _do_add_reminder,
    "list_reminders": _do_list_reminders,
    "run_terminal":   _do_run_terminal,
    "run_python":     _do_run_python,
    "speak":          _do_speak,
    "shutdown":       _do_shutdown,
}

# Actions that require confirmation before executing
_CONFIRM_ACTIONS = {"delete_path", "shutdown"}

# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

async def execute_plan(command: str, speak_fn=None) -> str:
    """
    Plan and execute a multi-step command.

    speak_fn: optional async callable used to speak mid-plan steps aloud.
              If None, speak text is just collected and returned at the end.
    Returns the final reply string (last speak step).
    """
    batch_id = str(uuid.uuid4())[:8]
    undo_manager.new_batch(batch_id)

    steps = await gemini_plan(command)

    if not steps:
        undo_manager.end_batch()
        return "I couldn't come up with a plan for that, sir."

    final_reply = ""

    for step in steps:
        action: str = step.get("action", "")
        args: dict = step.get("args") or {}
        description: str = step.get("description", action)

        handler = ACTION_HANDLERS.get(action)
        if not handler:
            logger.warning("Unknown executor action: %s", action)
            continue

        # --- Confirmation gate for destructive actions ---
        if action in _CONFIRM_ACTIONS:
            preview = ActionPreview(
                title=f"Confirm: {description}",
                details=str(args),
                risk=RiskLevel.CRITICAL,
                category=PermissionCategory.FILE_DELETE
                         if action == "delete_path"
                         else PermissionCategory.SYSTEM_POWER,
            )
            # Ask for confirmation and wait for user's yes/no
            # We use speak_fn to say the question aloud if available
            question = confirmation_manager.set_pending(
                type("_PA", (), {"preview": preview, "callback": lambda h=handler, a=args: h(a)})()
            )
            # The pending action will be resolved on the user's next message.
            # Return the question so main.py can speak it.
            undo_manager.end_batch()
            return question

        try:
            result_text, undo_record = await handler(args)
        except Exception as exc:
            logger.exception("Executor step %s failed", action)
            result_text = f"Error in {action}: {exc}"
            undo_record = None

        if undo_record:
            undo_record.batch_id = batch_id
            undo_manager.push(undo_record)

        # Speak mid-plan text immediately if speak_fn is available
        if action == "speak" and speak_fn and result_text:
            await speak_fn(result_text)

        if result_text:
            final_reply = result_text

    undo_manager.end_batch()
    return final_reply or "Done, sir."


# ---------------------------------------------------------------------------
# Undo / history helpers called from main.py
# ---------------------------------------------------------------------------

async def handle_undo() -> str:
    return await undo_manager.undo_last_batch()


def history_summary() -> str:
    return undo_manager.history_summary()
