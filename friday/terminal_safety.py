"""Central terminal command risk classification.

Friday does not execute arbitrary terminal commands yet. This module defines the
shared policy that any future terminal tool must use before execution.
"""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import List

from friday.safety import RiskLevel, is_protected_path


DANGEROUS_TOKENS = {
    "rm", "del", "erase", "rmdir", "format", "shutdown", "restart-computer",
    "remove-item", "set-executionpolicy", "reg", "diskpart",
}


@dataclass
class CommandRisk:
    command: str
    risk: RiskLevel
    reasons: List[str]
    dry_run: str


def classify_command(command: str) -> CommandRisk:
    """Classify a terminal command before any execution is allowed."""
    reasons: List[str] = []
    try:
        parts = shlex.split(command, posix=False)
    except ValueError:
        parts = command.split()

    lowered = [part.lower() for part in parts]
    risk = RiskLevel.LOW

    if any(token in lowered for token in DANGEROUS_TOKENS):
        risk = RiskLevel.CRITICAL
        reasons.append("contains destructive or system-level command")

    if any(part in {"-r", "-recurse", "/s", "/q", "-force"} for part in lowered):
        risk = RiskLevel.HIGH if risk != RiskLevel.CRITICAL else risk
        reasons.append("contains recursive or force flag")

    for part in parts:
        if ":" in part or part.startswith(("C:\\", "C:/")):
            candidate = Path(part.strip('"'))
            if is_protected_path(candidate):
                risk = RiskLevel.CRITICAL
                reasons.append(f"targets protected path: {candidate}")

    if not reasons:
        reasons.append("no high-risk pattern detected")

    return CommandRisk(
        command=command,
        risk=risk,
        reasons=reasons,
        dry_run=f"Command preview only; not executed: {command}",
    )
