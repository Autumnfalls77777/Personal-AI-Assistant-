"""Async local file indexing and fuzzy search."""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path
from typing import List, Optional

from friday.app_config import settings
from friday.observability import logger
from friday.safety import is_safe_path


@dataclass
class FileRecord:
    name: str
    path: str
    extension: str
    is_dir: bool
    size: int
    modified_at: float


class FileIndex:
    """Small in-memory index for common user folders."""

    def __init__(self) -> None:
        self.records: List[FileRecord] = []
        self.last_scan: float = 0.0
        self._scan_lock = asyncio.Lock()

    async def ensure_index(self, max_age_seconds: int = 900) -> None:
        if self.records and time.time() - self.last_scan < max_age_seconds:
            return
        async with self._scan_lock:
            if self.records and time.time() - self.last_scan < max_age_seconds:
                return
            await self.scan()

    async def scan(self) -> None:
        """Scan configured roots in a worker thread to keep the loop responsive."""
        self.records = await asyncio.to_thread(self._scan_sync)
        self.last_scan = time.time()
        logger.info("Indexed %s local files/folders.", len(self.records))

    def _scan_sync(self) -> List[FileRecord]:
        records: List[FileRecord] = []
        ignored_dirs = {".git", "__pycache__", "node_modules", ".venv", "venv"}

        for root in settings.file_index_roots:
            root_path = Path(root).expanduser()
            if not root_path.exists() or not is_safe_path(root_path):
                logger.warning("Skipping unsafe or missing index root: %s", root_path)
                continue
            for current, dirs, files in os.walk(root_path):
                dirs[:] = [d for d in dirs if d not in ignored_dirs]
                current_path = Path(current)
                try:
                    stat = current_path.stat()
                    records.append(
                        FileRecord(
                            name=current_path.name,
                            path=str(current_path),
                            extension="",
                            is_dir=True,
                            size=0,
                            modified_at=stat.st_mtime,
                        )
                    )
                except OSError:
                    pass

                for filename in files:
                    if len(records) >= settings.file_index_limit:
                        return records
                    path = current_path / filename
                    try:
                        stat = path.stat()
                    except OSError:
                        continue
                    records.append(
                        FileRecord(
                            name=filename,
                            path=str(path),
                            extension=path.suffix.lower(),
                            is_dir=False,
                            size=stat.st_size,
                            modified_at=stat.st_mtime,
                        )
                    )
        return records[: settings.file_index_limit]

    async def search(self, query: str, folders_only: bool = False, limit: int = 5) -> List[dict]:
        await self.ensure_index()
        query_norm = query.lower().strip()
        scored = []
        for record in self.records:
            if folders_only and not record.is_dir:
                continue
            haystack = f"{record.name} {record.path}".lower()
            ratio = SequenceMatcher(None, query_norm, record.name.lower()).ratio()
            contains_bonus = 0.45 if query_norm in haystack else 0.0
            score = ratio + contains_bonus
            if score > 0.35:
                scored.append((score, record))
        scored.sort(key=lambda item: item[0], reverse=True)
        return [asdict(record) | {"score": round(score, 3)} for score, record in scored[:limit]]


file_index = FileIndex()
