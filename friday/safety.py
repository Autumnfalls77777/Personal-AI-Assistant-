"""Safety primitives for tool execution and sensitive local actions."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Awaitable, Callable, Optional

from friday.app_config import settings


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class PermissionCategory(str, Enum):
    READ_ONLY = "read_only"
    APP_LAUNCH = "app_launch"
    FILE_OPEN = "file_open"
    FILE_MODIFY = "file_modify"
    SYSTEM_POWER = "system_power"
    TERMINAL = "terminal"
    NETWORK_SEND = "network_send"
    BROWSER_AUTOMATION = "browser_automation"
    FILE_DELETE = "file_delete"
    FILE_BULK = "file_bulk"


@dataclass
class ActionPreview:
    """Human-readable preview used before executing sensitive actions."""

    title: str
    details: str
    risk: RiskLevel
    category: PermissionCategory


@dataclass
class PendingAction:
    preview: ActionPreview
    callback: Callable[[], Awaitable[str]]


class ConfirmationManager:
    """Stores one pending confirmation for the next yes/no user response."""

    def __init__(self) -> None:
        self.pending: Optional[PendingAction] = None

    def requires_confirmation(self, risk: RiskLevel) -> bool:
        return risk in {RiskLevel.MEDIUM, RiskLevel.HIGH, RiskLevel.CRITICAL}

    def set_pending(self, action: PendingAction) -> str:
        self.pending = action
        return (
            f"{action.preview.title} {action.preview.details} "
            "Say yes to confirm or no to cancel."
        )

    async def handle_response(self, user_input: str) -> Optional[str]:
        if not self.pending:
            return None

        lower = user_input.lower().strip()
        if lower in {"yes", "yeah", "yep", "confirm", "do it", "go ahead"}:
            action = self.pending
            self.pending = None
            return await action.callback()
        if lower in {"no", "nope", "cancel", "stop", "don't", "do not"}:
            self.pending = None
            return "Cancelled."
        return "Please say yes to confirm or no to cancel."


confirmation_manager = ConfirmationManager()


def _resolve(path: str | Path) -> Path:
    return Path(path).expanduser().resolve()


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def is_protected_path(path: str | Path) -> bool:
    """Return True for paths Friday should not touch without explicit approval."""
    target = _resolve(path)
    home = Path.home().resolve()
    users_root = home.parent
    app_data = home / "AppData"
    protected = [_resolve(root) for root in settings.protected_roots]

    if target in {home, users_root}:
        return True
    if target == app_data or _is_relative_to(target, app_data):
        return True
    return any(target == root or _is_relative_to(target, root) for root in protected)


def is_safe_path(path: str | Path) -> bool:
    """Return True when a path is inside an explicitly configured safe root."""
    target = _resolve(path)
    if is_protected_path(target):
        return False
    for root in settings.safe_search_roots:
        root_path = _resolve(root)
        if target == root_path or _is_relative_to(target, root_path):
            return True
    return False


def safety_explanation(path: str | Path) -> str:
    target = _resolve(path)
    if is_protected_path(target):
        return f"Access to protected path {target} requires explicit approval."
    if not is_safe_path(target):
        return f"Path {target} is outside Friday's configured safe roots."
    return f"Path {target} is within an approved safe root."
