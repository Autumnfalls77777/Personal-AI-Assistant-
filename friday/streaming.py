"""Streaming response interfaces for future incremental TTS."""

from __future__ import annotations

from typing import AsyncIterator


async def stream_text(text: str, chunk_size: int = 80) -> AsyncIterator[str]:
    """Yield text chunks without blocking; useful as a compatibility fallback."""
    for index in range(0, len(text), chunk_size):
        yield text[index : index + chunk_size]


async def speak_stream(text: str, speak_callback) -> None:
    """Speak chunks sequentially while preserving the existing TTS callback API."""
    async for chunk in stream_text(text):
        await speak_callback(chunk)
