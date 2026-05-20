"""Local PC tools and command routing for Friday."""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import webbrowser
from pathlib import Path
from typing import Optional

from friday.browser_automation import browser_extract_text
from friday.file_ops import copy_path, create_folder, move_path, recycle_or_delete, rename_path
from friday.file_index import file_index
from friday.habits import habit_tracker
from friday.intent_parser import IntentNormalizer
from friday.observability import metrics
from friday.reminders import parse_reminder, reminder_manager
from friday.safety import (
    ActionPreview,
    PermissionCategory,
    RiskLevel,
    confirmation_manager,
    is_safe_path,
    safety_explanation,
)
from friday.tool_registry import Tool, registry


KNOWN_WEBSITES = {
    "google": "https://google.com",
    "youtube": "https://youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "chatgpt": "https://chatgpt.com",
    "aniwave": "https://aniwave.to",
}

SAFE_APPS = {
    "notepad": "notepad.exe",
    "calculator": "calc.exe",
    "calc": "calc.exe",
    "explorer": "explorer.exe",
    "paint": "mspaint.exe",
    "cmd": "cmd.exe",
    "powershell": "powershell.exe",
    "vscode": "code",
    "vs code": "code",
    "chrome": "chrome",
    "brave": "brave",
    "spotify": "spotify",
    "discord": "discord",
    "antigravity": "antigravity",
}

intent_normalizer = IntentNormalizer(SAFE_APPS, KNOWN_WEBSITES)


async def _open_website(url: str) -> str:
    await asyncio.to_thread(webbrowser.open, url)
    return "Opening website now."


async def _launch_app(app: str) -> str:
    command = SAFE_APPS.get(app.lower(), app)
    await asyncio.to_thread(subprocess.Popen, command, shell=False)
    habit_tracker.record("open_app", app)
    return f"Opening {app}."


async def _open_path(path: str) -> str:
    target = Path(path)
    if not target.exists():
        return "I couldn't find that path."
    if not is_safe_path(target):
        return safety_explanation(target)
    await asyncio.to_thread(os.startfile, str(target))
    return f"Opening {target.name}."


async def _search_files(query: str, folders_only: bool = False) -> str:
    results = await file_index.search(query, folders_only=folders_only)
    if not results:
        return "I couldn't find matching folders." if folders_only else "I couldn't find matching files."
    lines = []
    for item in results[:5]:
        kind = "folder" if item["is_dir"] else "file"
        lines.append(f"{item['name']} ({kind}) - {item['path']}")
    return "Top matches:\n" + "\n".join(lines)


async def _file_metadata(path: str) -> str:
    target = Path(path)
    if not target.exists():
        return "I couldn't find that file or folder."
    if not is_safe_path(target):
        return safety_explanation(target)
    stat = target.stat()
    kind = "Folder" if target.is_dir() else "File"
    return (
        f"{kind}: {target.name}\n"
        f"Path: {target}\n"
        f"Size: {stat.st_size} bytes\n"
        f"Modified: {stat.st_mtime}"
    )


async def _shutdown(action: str) -> str:
    args = ["shutdown", "/s" if action == "shutdown" else "/r", "/t", "0"]
    await asyncio.to_thread(subprocess.Popen, args)
    return f"{action.title()} command sent."


async def _browser_extract(url: str) -> str:
    return await browser_extract_text(url)


async def _add_reminder(text: str) -> str:
    reminder = parse_reminder(text)
    if not reminder:
        return "I couldn't parse the reminder time locally."
    reminder_manager.add(reminder)
    return f"Saved reminder: {reminder.title} at {reminder.due_datetime}."


async def _list_reminders() -> str:
    pending = reminder_manager.pending()
    if not pending:
        return "You have no pending reminders."
    lines = [f"{item.id[:8]} - {item.title} - {item.due_datetime}" for item in pending[:10]]
    return "Pending reminders:\n" + "\n".join(lines)


def _register_tools() -> None:
    registry.register(Tool("open_website", "Open a website in the default browser.", PermissionCategory.READ_ONLY, RiskLevel.LOW, _open_website))
    registry.register(Tool("launch_app", "Launch a local application.", PermissionCategory.APP_LAUNCH, RiskLevel.LOW, _launch_app))
    registry.register(Tool("open_path", "Open a local file or folder.", PermissionCategory.FILE_OPEN, RiskLevel.LOW, _open_path))
    registry.register(Tool("search_files", "Search indexed local files and folders.", PermissionCategory.READ_ONLY, RiskLevel.LOW, _search_files))
    registry.register(Tool("file_metadata", "Read basic file metadata.", PermissionCategory.READ_ONLY, RiskLevel.LOW, _file_metadata))
    registry.register(Tool("shutdown", "Power operation on this PC.", PermissionCategory.SYSTEM_POWER, RiskLevel.CRITICAL, _shutdown))
    registry.register(Tool("browser_extract", "Extract text from a web page with browser automation.", PermissionCategory.BROWSER_AUTOMATION, RiskLevel.MEDIUM, _browser_extract, timeout_seconds=30))
    registry.register(Tool("add_reminder", "Create a structured reminder.", PermissionCategory.READ_ONLY, RiskLevel.LOW, _add_reminder))
    registry.register(Tool("list_reminders", "List pending reminders.", PermissionCategory.READ_ONLY, RiskLevel.LOW, _list_reminders))
    registry.register(Tool("create_folder", "Create a folder inside a safe root.", PermissionCategory.FILE_MODIFY, RiskLevel.MEDIUM, create_folder))
    registry.register(Tool("copy_path", "Copy a file or folder inside safe roots.", PermissionCategory.FILE_MODIFY, RiskLevel.MEDIUM, copy_path))
    registry.register(Tool("move_path", "Move a file or folder inside safe roots.", PermissionCategory.FILE_MODIFY, RiskLevel.HIGH, move_path))
    registry.register(Tool("rename_path", "Rename a file or folder inside safe roots.", PermissionCategory.FILE_MODIFY, RiskLevel.MEDIUM, rename_path))
    registry.register(Tool("delete_path", "Move a file or folder to recycle bin when possible.", PermissionCategory.FILE_DELETE, RiskLevel.CRITICAL, recycle_or_delete))


_register_tools()


def _extract_after_verbs(text: str, verbs: tuple[str, ...]) -> str:
    pattern = r"^(?:" + "|".join(re.escape(verb) for verb in verbs) + r")\s+"
    return re.sub(pattern, "", text.lower().strip()).strip()


async def route_local_intent(user_input: str) -> Optional[str]:
    """Handle deterministic local commands before any AI provider is called."""
    pending_response = await confirmation_manager.handle_response(user_input)
    if pending_response is not None:
        metrics.local_routes += 1
        return pending_response

    text = user_input.lower().strip()

    if text in {"system status", "diagnostics", "friday diagnostics"}:
        metrics.local_routes += 1
        return str(metrics.snapshot())

    if text in {"list reminders", "show reminders", "pending tasks", "show tasks"}:
        metrics.local_routes += 1
        return await registry.execute("list_reminders")

    reminder = parse_reminder(user_input)
    if reminder:
        metrics.local_routes += 1
        return await registry.execute("add_reminder", text=user_input)

    parsed = intent_normalizer.parse(user_input)
    if parsed and parsed.confidence >= 0.72:
        if parsed.action == "open_app":
            metrics.local_routes += 1
            return await registry.execute("launch_app", app=parsed.target)
        if parsed.action == "open_website":
            metrics.local_routes += 1
            habit_tracker.record("open_website", parsed.target)
            return await registry.execute("open_website", url=KNOWN_WEBSITES[parsed.target])
        if parsed.action == "open_url":
            metrics.local_routes += 1
            url = parsed.target if parsed.target.startswith(("http://", "https://")) else f"https://{parsed.target}"
            return await registry.execute("open_website", url=url)

    for name, url in KNOWN_WEBSITES.items():
        if text in {f"open {name}", f"launch {name}", f"go to {name}"}:
            metrics.local_routes += 1
            habit_tracker.record("open_website", name)
            return await registry.execute("open_website", url=url)

    if text.startswith(("open website ", "go to website ")):
        url = _extract_after_verbs(text, ("open website", "go to website"))
        if "." in url:
            metrics.local_routes += 1
            if not url.startswith(("http://", "https://")):
                url = f"https://{url}"
            return await registry.execute("open_website", url=url)

    if text.startswith(("open ", "launch ", "start ")):
        target = _extract_after_verbs(text, ("open", "launch", "start"))
        if target in SAFE_APPS:
            metrics.local_routes += 1
            return await registry.execute("launch_app", app=target)

        possible_path = Path(target.strip('"'))
        if possible_path.exists():
            metrics.local_routes += 1
            return await registry.execute("open_path", path=str(possible_path))

        matches = await file_index.search(target, limit=1)
        if matches:
            metrics.local_routes += 1
            return await registry.execute("open_path", path=matches[0]["path"])

    if text.startswith(("search files for ", "find file ", "find files ", "search file ")):
        query = _extract_after_verbs(text, ("search files for", "find file", "find files", "search file"))
        metrics.local_routes += 1
        return await registry.execute("search_files", query=query, folders_only=False)

    if text.startswith(("find folder ", "search folder ", "search folders for ")):
        query = _extract_after_verbs(text, ("find folder", "search folder", "search folders for"))
        metrics.local_routes += 1
        return await registry.execute("search_files", query=query, folders_only=True)

    if text.startswith(("metadata for ", "file info for ")):
        path = _extract_after_verbs(text, ("metadata for", "file info for"))
        metrics.local_routes += 1
        return await registry.execute("file_metadata", path=path)

    if text.startswith(("extract page ", "read website ")):
        url = _extract_after_verbs(text, ("extract page", "read website"))
        if not url.startswith(("http://", "https://")):
            url = f"https://{url}"
        preview = ActionPreview(
            title="Allow browser automation?",
            details=f"Friday will open and read text from {url}.",
            risk=RiskLevel.MEDIUM,
            category=PermissionCategory.BROWSER_AUTOMATION,
        )
        metrics.local_routes += 1
        return await registry.execute("browser_extract", preview=preview, url=url)

    if text.startswith("create folder "):
        path = _extract_after_verbs(text, ("create folder",))
        preview = ActionPreview(
            title="Create folder?",
            details=f"Target: {path}",
            risk=RiskLevel.MEDIUM,
            category=PermissionCategory.FILE_MODIFY,
        )
        metrics.local_routes += 1
        return await registry.execute("create_folder", preview=preview, path=path)

    if text.startswith(("delete file ", "delete folder ", "delete ")):
        path = _extract_after_verbs(text, ("delete file", "delete folder", "delete"))
        preview = ActionPreview(
            title="Delete path?",
            details=f"Friday will move this to recycle bin when possible: {path}",
            risk=RiskLevel.CRITICAL,
            category=PermissionCategory.FILE_DELETE,
        )
        metrics.local_routes += 1
        return await registry.execute("delete_path", preview=preview, path=path)

    if text in {"shutdown", "shutdown pc", "shut down pc", "restart", "restart pc"}:
        action = "restart" if "restart" in text else "shutdown"
        preview = ActionPreview(
            title=f"Are you sure you want me to {action} this PC?",
            details="This will interrupt your current session.",
            risk=RiskLevel.CRITICAL,
            category=PermissionCategory.SYSTEM_POWER,
        )
        metrics.local_routes += 1
        return await registry.execute("shutdown", preview=preview, action=action)

    return None


def handle_tools(user_input):
    """Backward-compatible synchronous wrapper for older callers."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(route_local_intent(user_input))
    return None


def open_website(url):
    return asyncio.run(registry.execute("open_website", url=url))


def run_system_command(command):
    if command in SAFE_APPS:
        return asyncio.run(registry.execute("launch_app", app=command))
    return "Command not recognized or unsafe."
