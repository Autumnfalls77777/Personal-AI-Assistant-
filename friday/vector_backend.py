"""Optional persistent vector backend adapter for memory."""

from __future__ import annotations

from typing import List, Optional

from friday.app_config import settings
from friday.observability import logger


class VectorBackend:
    """Small adapter that keeps memory.py independent from Chroma/FAISS details."""

    def __init__(self) -> None:
        self.backend = settings.vector_backend
        self.available = False
        self._collection = None
        self._init_backend()

    def _init_backend(self) -> None:
        if self.backend != "chromadb":
            return
        try:
            import chromadb
        except ImportError:
            logger.warning("ChromaDB requested but not installed; using fallback memory search.")
            return
        client = chromadb.PersistentClient(path="friday/chroma_memory")
        self._collection = client.get_or_create_collection("friday_memories")
        self.available = True

    def upsert(self, memory_id: str, text: str, metadata: dict) -> None:
        if not self.available:
            return
        self._collection.upsert(ids=[memory_id], documents=[text], metadatas=[metadata])

    def query(self, text: str, limit: int) -> Optional[List[str]]:
        if not self.available:
            return None
        result = self._collection.query(query_texts=[text], n_results=limit)
        ids = result.get("ids", [[]])[0]
        return ids


vector_backend = VectorBackend()
