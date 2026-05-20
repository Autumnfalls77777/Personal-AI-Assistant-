"""Runtime configuration loaded from defaults, config.json, and .env."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv


CONFIG_FILE = Path("friday/config.json")


@dataclass
class FridaySettings:
    ai_provider: str = "gemini"
    gemini_model: str = "gemini-1.5-flash"
    ollama_model: str = "llama3.2:1b"
    ollama_host: str = "http://localhost:11434"
    max_prompt_chars: int = 3500
    max_recent_messages: int = 6
    max_relevant_memories: int = 5
    max_output_tokens: int = 150
    cache_expiry_hours: int = 24
    debug_mode: bool = True
    file_index_roots: List[str] = None
    file_index_limit: int = 5000
    tool_timeout_seconds: float = 15.0
    local_only_mode: bool = False
    wake_word_enabled: bool = False
    wake_word_backend: str = "keyboard"
    wake_words: List[str] = None
    microphone_device: Optional[str] = None
    wake_greeting: str = "Good Day Sir"
    safe_search_roots: List[str] = None
    protected_roots: List[str] = None
    browser_automation_enabled: bool = False
    vector_backend: str = "fallback"
    reminder_check_interval_seconds: int = 60

    def __post_init__(self) -> None:
        if self.safe_search_roots is None:
            self.safe_search_roots = [
                str(Path.cwd()),
                str(Path.home() / "Desktop"),
                str(Path.home() / "Documents"),
                str(Path.home() / "Downloads"),
            ]
        if self.file_index_roots is None:
            self.file_index_roots = list(self.safe_search_roots)
        if self.wake_words is None:
            self.wake_words = ["friday"]
        if self.protected_roots is None:
            self.protected_roots = [
                "C:/Windows",
                "C:/Program Files",
                "C:/Program Files (x86)",
                "C:/System32",
            ]


def _load_json_config() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def load_settings() -> FridaySettings:
    """Load config without printing secrets or exposing environment values."""
    load_dotenv()
    raw = _load_json_config()
    settings = FridaySettings(**{k: v for k, v in raw.items() if hasattr(FridaySettings, k)})

    settings.ai_provider = os.getenv("AI_PROVIDER", settings.ai_provider).lower()
    settings.gemini_model = os.getenv("MODEL_NAME", settings.gemini_model)
    settings.ollama_model = os.getenv("OLLAMA_MODEL", settings.ollama_model)
    settings.ollama_host = os.getenv("OLLAMA_HOST", settings.ollama_host)
    settings.debug_mode = os.getenv("DEBUG_MODE", str(settings.debug_mode)).lower() == "true"
    settings.local_only_mode = os.getenv("LOCAL_ONLY_MODE", str(settings.local_only_mode)).lower() == "true"
    settings.wake_word_enabled = os.getenv("WAKE_WORD_ENABLED", str(settings.wake_word_enabled)).lower() == "true"
    settings.wake_word_backend = os.getenv("WAKE_WORD_BACKEND", settings.wake_word_backend).lower()
    settings.microphone_device = os.getenv("MICROPHONE_DEVICE", settings.microphone_device)
    settings.wake_greeting = os.getenv("WAKE_GREETING", settings.wake_greeting)
    settings.browser_automation_enabled = os.getenv(
        "BROWSER_AUTOMATION_ENABLED", str(settings.browser_automation_enabled)
    ).lower() == "true"
    settings.vector_backend = os.getenv("VECTOR_BACKEND", settings.vector_backend).lower()
    wake_words = os.getenv("WAKE_WORDS")
    if wake_words:
        settings.wake_words = [word.strip().lower() for word in wake_words.split(",") if word.strip()]
    safe_roots = os.getenv("SAFE_SEARCH_ROOTS")
    if safe_roots:
        settings.safe_search_roots = [root.strip() for root in safe_roots.split(";") if root.strip()]
        settings.file_index_roots = list(settings.safe_search_roots)
    return settings


settings = load_settings()
