"""Lightweight local intent normalization for deterministic commands.

This module improves local command handling without using Gemini. It strips
filler words, maps aliases, and fuzzy-matches known apps/sites/workflows.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import get_close_matches
from typing import Dict, Optional


FILLER_PHRASES = [
    "can you", "could you", "please", "bro", "hey friday", "friday",
    "i want to", "i wanna", "i need to", "i need", "take me to",
    "open up", "fire up", "start up", "for me", "right now",
]

COMMAND_VERBS = {
    "open", "launch", "start", "go", "visit", "play", "watch", "code",
    "search", "find", "show", "take",
}


@dataclass
class ParsedIntent:
    action: str
    target: str
    confidence: float
    raw: str


class IntentNormalizer:
    """Dependency-free local parser for common desktop commands."""

    def __init__(self, apps: Dict[str, str], websites: Dict[str, str]) -> None:
        self.apps = apps
        self.websites = websites
        self.aliases = {
            "visual studio code": "vscode",
            "vs code": "vscode",
            "coding": "vscode",
            "code editor": "vscode",
            "music": "spotify",
            "songs": "spotify",
            "anime": "aniwave",
            "github.com": "github",
            "mail": "gmail",
            "google mail": "gmail",
            "chat gpt": "chatgpt",
            "chat gpt.com": "chatgpt",
        }

    def normalize_text(self, text: str) -> str:
        normalized = text.lower().strip()
        normalized = re.sub(r"[^a-z0-9.\-:/\\ ]+", " ", normalized)
        for phrase in FILLER_PHRASES:
            normalized = re.sub(rf"\b{re.escape(phrase)}\b", " ", normalized)
        normalized = " ".join(normalized.split())
        return normalized

    def parse(self, text: str) -> Optional[ParsedIntent]:
        normalized = self.normalize_text(text)
        if not normalized:
            return None

        words = normalized.split()
        action = next((word for word in words if word in COMMAND_VERBS), "")
        target = normalized
        if action:
            target = " ".join(word for word in words if word != action).strip()

        target = self._strip_connector_words(target)
        if action == "code" and not target:
            target = "vscode"
        if action in {"play", "watch"} and not target:
            target = "spotify" if action == "play" else ""
        target = self.aliases.get(target, target)

        if not action and target in self.aliases:
            target = self.aliases[target]
            action = "open"

        if target in self.apps:
            return ParsedIntent("open_app", target, 1.0, text)
        if target in self.websites:
            return ParsedIntent("open_website", target, 1.0, text)
        for alias, canonical in self.aliases.items():
            if alias in target:
                if canonical in self.apps:
                    return ParsedIntent("open_app", canonical, 0.9, text)
                if canonical in self.websites:
                    return ParsedIntent("open_website", canonical, 0.9, text)
        for site in self.websites:
            if site in target:
                return ParsedIntent("open_website", site, 0.9, text)
        if "." in target and " " not in target:
            return ParsedIntent("open_url", target, 0.92, text)

        app_match = self._closest(target, self.apps)
        if app_match:
            return ParsedIntent("open_app", app_match, 0.78, text)

        site_match = self._closest(target, self.websites)
        if site_match:
            return ParsedIntent("open_website", site_match, 0.78, text)

        if "file" in words or "folder" in words:
            return ParsedIntent("search_folder" if "folder" in words else "search_file", target, 0.7, text)

        if action in {"open", "launch", "start"} and target:
            return ParsedIntent("open_unknown", target, 0.55, text)

        return None

    def _strip_connector_words(self, target: str) -> str:
        target = re.sub(r"\b(on|for|to|the|a|an|my)\b", " ", target)
        return " ".join(target.split())

    def _closest(self, target: str, candidates: Dict[str, str]) -> Optional[str]:
        matches = get_close_matches(target, candidates.keys(), n=1, cutoff=0.72)
        return matches[0] if matches else None
