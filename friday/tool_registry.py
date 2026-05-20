"""Structured async tool registry with permissions, timeouts, and logging."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Awaitable, Callable, Dict, Optional

from friday.app_config import settings
from friday.observability import logger, metrics
from friday.safety import (
    ActionPreview,
    PendingAction,
    PermissionCategory,
    RiskLevel,
    confirmation_manager,
)


ToolHandler = Callable[..., Awaitable[str]]


@dataclass
class Tool:
    name: str
    description: str
    category: PermissionCategory
    risk: RiskLevel
    handler: ToolHandler
    timeout_seconds: Optional[float] = None


class ToolRegistry:
    """Central registry for all local capabilities."""

    def __init__(self) -> None:
        self._tools: Dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[Tool]:
        return self._tools.get(name)

    async def execute(self, name: str, preview: Optional[ActionPreview] = None, **kwargs) -> str:
        tool = self.get(name)
        if not tool:
            return "That tool is not available."

        async def run_tool() -> str:
            metrics.tool_calls += 1
            logger.info("Tool call: %s | category=%s | risk=%s", name, tool.category, tool.risk)
            try:
                timeout = tool.timeout_seconds or settings.tool_timeout_seconds
                return await asyncio.wait_for(tool.handler(**kwargs), timeout=timeout)
            except asyncio.TimeoutError:
                metrics.tool_failures += 1
                logger.warning("Tool timeout: %s", name)
                return "That action timed out."
            except Exception as exc:
                metrics.tool_failures += 1
                logger.exception("Tool failed: %s", name)
                return f"Tool failed: {exc}"

        if confirmation_manager.requires_confirmation(tool.risk):
            action_preview = preview or ActionPreview(
                title=f"Confirm {tool.name}.",
                details=tool.description,
                risk=tool.risk,
                category=tool.category,
            )
            return confirmation_manager.set_pending(PendingAction(action_preview, run_tool))

        return await run_tool()


registry = ToolRegistry()
