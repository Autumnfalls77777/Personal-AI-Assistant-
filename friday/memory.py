"""Semantic memory and context compression for Friday.

The implementation intentionally avoids mandatory heavy dependencies. It uses a
small hashing embedding fallback today, while the storage format and public API
are ready for ChromaDB, FAISS, or a local embedding model later.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from uuid import uuid4

from friday.app_config import settings
from friday.observability import logger
from friday.vector_backend import vector_backend


MEMORY_FILE = Path("friday/memory.json")
VECTOR_DIMS = 96
STOP_WORDS = {
    "the", "a", "an", "is", "are", "was", "were", "to", "in", "for", "of",
    "on", "and", "but", "with", "at", "by", "it", "this", "that", "i",
    "you", "he", "she", "we", "they", "my", "your", "what", "where",
    "when", "why", "how", "me", "be", "do", "does", "did",
}


@dataclass
class MemoryItem:
    text: str
    id: str = field(default_factory=lambda: str(uuid4()))
    memory_type: str = "general"
    importance: float = 0.5
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    frequency: int = 1
    embedding: List[float] = field(default_factory=list)


def _tokenize(text: str) -> List[str]:
    return [
        token for token in re.findall(r"[a-zA-Z0-9_']+", text.lower())
        if token not in STOP_WORDS and len(token) > 1
    ]


def _hash_embedding(text: str, dims: int = VECTOR_DIMS) -> List[float]:
    """Create a deterministic lightweight embedding without external models."""
    vector = [0.0] * dims
    for token in _tokenize(text):
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:2], "big") % dims
        sign = 1.0 if digest[2] % 2 == 0 else -1.0
        vector[index] += sign

    norm = math.sqrt(sum(value * value for value in vector))
    if not norm:
        return vector
    return [round(value / norm, 6) for value in vector]


def _cosine(left: Iterable[float], right: Iterable[float]) -> float:
    pairs = list(zip(left, right))
    if not pairs:
        return 0.0
    return sum(a * b for a, b in pairs)


def _infer_memory_type(text: str) -> str:
    lower = text.lower()
    if any(word in lower for word in ["prefer", "like", "hate", "always", "never"]):
        return "preference"
    if any(word in lower for word in ["project", "repo", "code", "friday", "assistant"]):
        return "project"
    if any(word in lower for word in ["remind", "task", "todo", "deadline"]):
        return "task"
    if any(word in lower for word in ["contact", "friend", "email", "phone"]):
        return "contact"
    return "general"


def _importance_score(text: str) -> float:
    lower = text.lower()
    score = 0.45
    strong_markers = ["important", "remember", "always", "never", "deadline", "password"]
    if any(marker in lower for marker in strong_markers):
        score += 0.25
    if _infer_memory_type(text) in {"preference", "project", "task"}:
        score += 0.15
    if len(text) > 80:
        score += 0.1
    return min(score, 1.0)


class MemoryManager:
    """Stores short-term context and ranked long-term semantic memories."""

    _instance = None

    def __new__(cls, memory_file: Path | str = MEMORY_FILE):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init(Path(memory_file))
        return cls._instance

    def _init(self, memory_file: Path) -> None:
        self.memory_file = memory_file
        self.data: Dict[str, object] = {
            "long_term": [],
            "short_term": [],
            "summaries": [],
        }
        self.load_memory()

    def load_memory(self) -> None:
        if not self.memory_file.exists():
            self.save_memory()
            return

        try:
            self.data = json.loads(self.memory_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            logger.warning("Memory file could not be read; starting with empty memory.")
            self.data = {"long_term": [], "short_term": [], "summaries": []}

        self.data.setdefault("long_term", [])
        self.data.setdefault("short_term", [])
        self.data.setdefault("summaries", [])
        self._migrate_legacy_memories()

    def _migrate_legacy_memories(self) -> None:
        migrated = []
        changed = False
        for item in self.data.get("long_term", []):
            if isinstance(item, str):
                memory = MemoryItem(
                    text=item,
                    memory_type=_infer_memory_type(item),
                    importance=_importance_score(item),
                    embedding=_hash_embedding(item),
                )
                migrated.append(asdict(memory))
                changed = True
            elif isinstance(item, dict):
                item.setdefault("memory_type", _infer_memory_type(item.get("text", "")))
                item.setdefault("id", str(uuid4()))
                item.setdefault("importance", _importance_score(item.get("text", "")))
                item.setdefault("created_at", time.time())
                item.setdefault("updated_at", time.time())
                item.setdefault("frequency", 1)
                if not item.get("embedding"):
                    item["embedding"] = _hash_embedding(item.get("text", ""))
                    changed = True
                migrated.append(item)
        self.data["long_term"] = migrated
        if changed:
            self.save_memory()

    def save_memory(self) -> None:
        self.memory_file.parent.mkdir(parents=True, exist_ok=True)
        self.memory_file.write_text(json.dumps(self.data, indent=2), encoding="utf-8")

    def add_short_term(self, text: str) -> None:
        text = " ".join(text.strip().split())
        if not text:
            return
        short_term = self.data.setdefault("short_term", [])
        if not short_term or short_term[-1] != text:
            short_term.append(text)
            if len(short_term) > max(12, settings.max_recent_messages * 3):
                self._summarize_old_context()
            self.data["short_term"] = short_term[-24:]
            self.save_memory()

    def _summarize_old_context(self) -> None:
        short_term = self.data.get("short_term", [])
        if len(short_term) <= settings.max_recent_messages:
            return
        old = short_term[: -settings.max_recent_messages]
        summary = self._compress_lines(old, max_chars=550)
        if summary:
            self.data.setdefault("summaries", []).append(
                {"text": summary, "created_at": time.time()}
            )
            self.data["summaries"] = self.data["summaries"][-8:]

    def _compress_lines(self, lines: List[str], max_chars: int) -> str:
        joined = " ".join(" ".join(line.split()) for line in lines)
        if len(joined) <= max_chars:
            return joined
        return joined[: max_chars - 3].rstrip() + "..."

    def add_long_term(
        self,
        text: str,
        memory_type: Optional[str] = None,
        importance: Optional[float] = None,
    ) -> None:
        text = " ".join(text.strip().split())
        if not text:
            return

        duplicate = self._find_duplicate(text)
        if duplicate:
            duplicate["frequency"] = int(duplicate.get("frequency", 1)) + 1
            duplicate["updated_at"] = time.time()
            duplicate["importance"] = min(1.0, float(duplicate.get("importance", 0.5)) + 0.03)
            self.save_memory()
            return

        memory = MemoryItem(
            text=text,
            memory_type=memory_type or _infer_memory_type(text),
            importance=importance if importance is not None else _importance_score(text),
            embedding=_hash_embedding(text),
        )
        record = asdict(memory)
        self.data.setdefault("long_term", []).append(record)
        vector_backend.upsert(record["id"], record["text"], {"memory_type": record["memory_type"]})
        self.save_memory()

    def _find_duplicate(self, text: str) -> Optional[dict]:
        text_norm = text.lower().strip()
        query_embedding = _hash_embedding(text)
        for item in self.data.get("long_term", []):
            existing = item.get("text", "").lower().strip()
            if existing == text_norm:
                return item
            if _cosine(query_embedding, item.get("embedding", [])) > 0.92:
                return item
        return None

    def semantic_search(self, query: str, limit: Optional[int] = None) -> List[dict]:
        """Return ranked memories using semantic similarity, recency, and importance."""
        limit = limit or settings.max_relevant_memories
        query_embedding = _hash_embedding(query)
        now = time.time()
        ranked = []

        for item in self.data.get("long_term", []):
            similarity = _cosine(query_embedding, item.get("embedding", []))
            age_days = max(0.0, (now - float(item.get("updated_at", now))) / 86400)
            recency = 1.0 / (1.0 + age_days / 30.0)
            importance = float(item.get("importance", 0.5))
            frequency = min(1.0, math.log1p(int(item.get("frequency", 1))) / 3.0)
            score = (similarity * 0.62) + (importance * 0.22) + (recency * 0.11) + (frequency * 0.05)
            if score > 0.18 or similarity > 0.12:
                ranked.append({**item, "score": round(score, 4)})

        ranked.sort(key=lambda item: item["score"], reverse=True)
        backend_ids = vector_backend.query(query, limit)
        if backend_ids:
            order = {memory_id: index for index, memory_id in enumerate(backend_ids)}
            ranked.sort(key=lambda item: order.get(item.get("id"), len(order)))
        return ranked[:limit]

    def build_context(self, user_message: str) -> str:
        """Build a compact context block that never dumps the full memory store."""
        parts = []
        relevant = self.semantic_search(user_message, settings.max_relevant_memories)
        if relevant:
            memories = [f"- {item['text']}" for item in relevant]
            parts.append("Relevant memories:\n" + "\n".join(memories))

        summaries = self.data.get("summaries", [])[-2:]
        if summaries:
            parts.append("Older summary:\n" + " ".join(item["text"] for item in summaries))

        recent = self.data.get("short_term", [])[-settings.max_recent_messages :]
        if recent:
            parts.append("Recent context:\n" + "\n".join(recent))

        context = "\n\n".join(parts)
        if len(context) > settings.max_prompt_chars:
            context = context[: settings.max_prompt_chars].rstrip() + "..."
        return context

    def get_memories(self) -> dict:
        """Return the backing data for compatibility with older modules."""
        return self.data

    def extract_memory(self, user_message: str) -> Optional[str]:
        lower = user_message.lower()
        triggers = ["remember this", "save this", "remember that", "store this", "remember"]
        for trigger in triggers:
            if lower.startswith(trigger) or trigger in lower:
                cleaned = re.sub(re.escape(trigger), "", user_message, flags=re.IGNORECASE).strip()
                cleaned = re.sub(r"^(that|this)\s+", "", cleaned, flags=re.IGNORECASE).strip()
                if cleaned:
                    self.add_long_term(cleaned)
                    return "I've saved that to memory."
        return None


_memory = MemoryManager()


def load_memory():
    return _memory.load_memory()


def save_memory(memory):
    _memory.data = memory
    _memory.save_memory()


def add_short_term(text):
    _memory.add_short_term(text)


def add_long_term(text):
    _memory.add_long_term(text)


def get_memories():
    return _memory.get_memories()


def get_relevant_memories(query, limit=None):
    return _memory.semantic_search(query, limit)


def build_context(query):
    return _memory.build_context(query)


def extract_memory(user_message):
    return _memory.extract_memory(user_message)
