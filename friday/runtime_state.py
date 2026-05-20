"""Shared runtime state for coordinating audio capture and playback."""

from __future__ import annotations

import threading
from contextlib import contextmanager


_speaking_lock = threading.RLock()
_speaking_event = threading.Event()

# Compatibility flag requested by the runtime patch. Use is_currently_speaking()
# for thread-safe checks inside listener loops.
is_speaking = False


def is_currently_speaking() -> bool:
    """Return True while Friday is generating or playing TTS audio."""
    return _speaking_event.is_set()


@contextmanager
def speaking_state():
    """Mark the microphone as locked while TTS is active."""
    global is_speaking
    with _speaking_lock:
        is_speaking = True
        _speaking_event.set()
    try:
        yield
    finally:
        with _speaking_lock:
            is_speaking = False
            _speaking_event.clear()
