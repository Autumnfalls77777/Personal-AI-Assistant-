"""Lightweight logging and runtime metrics for Friday."""

from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict


LOG_DIR = Path("friday/logs")
LOG_FILE = LOG_DIR / "friday.log"


def setup_logging(debug: bool = False) -> logging.Logger:
    """Configure a small rotating-free logger suitable for a desktop assistant."""
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("friday")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)

    if not logger.handlers:
        formatter = logging.Formatter(
            "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
        )
        file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger


logger = setup_logging()


@dataclass
class RuntimeMetrics:
    """In-process counters used for diagnostics and token optimization tracking."""

    gemini_calls: int = 0
    ollama_calls: int = 0
    local_routes: int = 0
    cache_hits: int = 0
    tool_calls: int = 0
    tool_failures: int = 0
    estimated_input_tokens: int = 0
    estimated_output_tokens: int = 0
    timings: Dict[str, float] = field(default_factory=dict)

    def estimate_tokens(self, text: str) -> int:
        """Cheap token estimate that avoids tokenizer dependencies."""
        return max(1, len(text) // 4) if text else 0

    def add_prompt(self, prompt: str) -> None:
        self.estimated_input_tokens += self.estimate_tokens(prompt)

    def add_output(self, output: str) -> None:
        self.estimated_output_tokens += self.estimate_tokens(output)

    def snapshot(self) -> dict:
        return {
            "gemini_calls": self.gemini_calls,
            "ollama_calls": self.ollama_calls,
            "local_routes": self.local_routes,
            "cache_hits": self.cache_hits,
            "tool_calls": self.tool_calls,
            "tool_failures": self.tool_failures,
            "estimated_input_tokens": self.estimated_input_tokens,
            "estimated_output_tokens": self.estimated_output_tokens,
            "timings": self.timings,
        }

    def save(self, path: str = "friday/metrics.json") -> None:
        Path(path).write_text(json.dumps(self.snapshot(), indent=2), encoding="utf-8")


metrics = RuntimeMetrics()


@contextmanager
def timed(name: str):
    """Record elapsed time for a named operation."""
    start = time.perf_counter()
    try:
        yield
    finally:
        metrics.timings[name] = round(time.perf_counter() - start, 4)
