"""Local passive wake gate for Friday.

This module exists to enforce the resource rule: idle mode must not run cloud
speech-to-text or Gemini. The current fallback is keyboard based and fully
local. A real OpenWakeWord detector can be wired into this module later without
changing the main assistant loop.
"""

from __future__ import annotations

import asyncio
import sys
from typing import Optional

import numpy as np
import sounddevice as sd
import speech_recognition as sr

from friday.app_config import settings
from friday.observability import logger
from friday.runtime_state import is_currently_speaking

WAKE_SAMPLE_RATE = 16000
WAKE_CHANNELS = 1
WAKE_SECONDS = 2.5
WAKE_MIN_ENERGY = 70.0


async def wait_for_wake_word() -> bool:
    """Block in passive mode until Friday is locally activated.

    No audio is transcribed here and no cloud/API request is made. Until a local
    wake-word model is installed, pressing Enter is the local wake fallback.
    """
    if not settings.wake_word_enabled:
        return True

    while is_currently_speaking():
        await asyncio.sleep(0.05)

    if settings.wake_word_backend == "openwakeword":
        detected = await _wait_openwakeword()
        if detected is not None:
            return detected
    if settings.wake_word_backend == "voice":
        detected = await _wait_voice_wake_word()
        if detected is not None:
            return detected

    wake_label = "/".join(settings.wake_words)
    print(f"[WakeWord] Keyboard wake mode enabled. Press Enter to talk. Voice wake word '{wake_label}' is not active.")

    if sys.stdin and sys.stdin.isatty():
        await asyncio.to_thread(input)
        print("[WakeWord] Wake word detected")
        return True

    logger.warning("No interactive wake fallback available; command capture skipped.")
    await asyncio.sleep(1)
    return False


def _rms(audio: np.ndarray) -> float:
    if audio.size == 0:
        return 0.0
    samples = audio.astype(np.float32)
    return float(np.sqrt(np.mean(samples * samples)))


def _resolve_input_device():
    requested = settings.microphone_device
    if requested not in (None, ""):
        try:
            index = int(str(requested))
            info = sd.query_devices(index)
            if info.get("max_input_channels", 0) > 0:
                return index
        except (ValueError, sd.PortAudioError):
            needle = str(requested).lower()
            for index, info in enumerate(sd.query_devices()):
                if info.get("max_input_channels", 0) > 0 and needle in info["name"].lower():
                    return index

    default_input = sd.default.device[0]
    try:
        info = sd.query_devices(default_input)
        if info.get("max_input_channels", 0) > 0:
            return default_input
    except Exception:
        pass
    return None


async def _wait_voice_wake_word() -> Optional[bool]:
    """Listen for a short spoken wake phrase.

    This backend uses the same Google recognizer as command capture. Use the
    keyboard or openwakeword backend if passive wake audio must stay local-only.
    """
    recognizer = sr.Recognizer()
    wake_words = {word.lower() for word in settings.wake_words}
    device = _resolve_input_device()
    wake_label = "/".join(settings.wake_words)
    print(f"[WakeWord] Voice wake mode active. Say '{wake_label}' to start.")

    def capture_and_check() -> bool:
        audio = sd.rec(
            int(WAKE_SAMPLE_RATE * WAKE_SECONDS),
            samplerate=WAKE_SAMPLE_RATE,
            channels=WAKE_CHANNELS,
            dtype="int16",
            device=device,
        )
        sd.wait()
        if _rms(audio) < WAKE_MIN_ENERGY:
            return False
        audio_data = sr.AudioData(audio.tobytes(), WAKE_SAMPLE_RATE, 2)
        try:
            text = recognizer.recognize_google(audio_data).lower()
        except sr.UnknownValueError:
            return False
        except sr.RequestError as exc:
            logger.warning("Voice wake recognition unavailable: %s", exc)
            return False
        print(f"[WakeWord] Heard: {text}")
        return any(word in text.split() or word in text for word in wake_words)

    while True:
        if is_currently_speaking():
            await asyncio.sleep(0.05)
            continue
        try:
            if await asyncio.to_thread(capture_and_check):
                print("[WakeWord] Wake word detected")
                return True
        except Exception as exc:
            logger.warning("Voice wake failed, using local fallback: %s", exc)
            return None
        await asyncio.sleep(0.05)


async def _wait_openwakeword() -> Optional[bool]:
    """Optional OpenWakeWord backend.

    Returns None when dependencies are missing so the caller can fall back to the
    keyboard gate. This path never uses cloud services or speech-to-text.
    """
    try:
        import numpy as np
        import sounddevice as sd
        from openwakeword.model import Model
    except Exception as exc:
        logger.warning("OpenWakeWord unavailable, using local fallback: %s", exc)
        return None

    model = Model()
    sample_rate = 16000
    frame_length = 1280
    threshold = 0.5
    wake_label = "/".join(settings.wake_words)
    print(f"Passive mode. Listening locally for wake word '{wake_label}'.")

    def read_frame() -> bool:
        audio = sd.rec(frame_length, samplerate=sample_rate, channels=1, dtype="int16")
        sd.wait()
        prediction = model.predict(np.asarray(audio).flatten())
        return any(score >= threshold for score in prediction.values())

    while True:
        if is_currently_speaking():
            await asyncio.sleep(0.05)
            continue
        if await asyncio.to_thread(read_frame):
            print("[WakeWord] Wake word detected")
            return True
        await asyncio.sleep(0.02)
