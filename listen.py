"""
listen.py — Microphone capture after wake activation.

Key fixes vs previous version:
  1. Calibration is LAZY — runs on first listen() call, not at import time.
     The old version calibrated at module import which raced with device init.
  2. Energy threshold is more permissive:
       - MIN_ENERGY_THRESHOLD: 80 → 50
       - ENERGY_MULTIPLIER:   1.6 → 1.2
  3. Block duration halved to 50 ms — catches speech onset faster.
  4. Silence gap extended to 1.2 s — stops cutting off slow speakers.
  5. DEBUG_ENERGY mode: set "debug_mode": true in friday/config.json to see
     live per-block energy bars in the terminal — use this to tune thresholds.
  6. Device resolution order improved: tries numeric index → name substring →
     system default → first available input.

If the mic still doesn't pick you up after these changes:
  a) Set "debug_mode": true in friday/config.json and run Friday.
  b) Speak and watch the [ENERGY] lines. If your voice stays below threshold,
     lower MIN_ENERGY_THRESHOLD in this file (try 30 or even 20).
  c) If NO [ENERGY] lines appear, sounddevice is using the wrong device.
     Run: python -c "import sounddevice as sd; print(sd.query_devices())"
     Find your mic's index and set "microphone_device": <index> in config.json.
"""

import time

import numpy as np
import sounddevice as sd
import speech_recognition as sr

from friday.app_config import settings
from friday.runtime_state import is_currently_speaking

recognizer = sr.Recognizer()

# ── Audio constants ──────────────────────────────────────────────────────────
SAMPLE_RATE = 16000
CHANNELS = 1
DTYPE = "int16"

# ── Tunable VAD constants ────────────────────────────────────────────────────
COMMAND_TIMEOUT_SECONDS = 8.0     # seconds to wait for speech to START
PHRASE_TIME_LIMIT_SECONDS = 20.0  # max recording length once speech starts
SILENCE_SECONDS = 1.5             # silence gap that ends the recording
ENERGY_MULTIPLIER = 1.1           # ambient_rms × this = energy threshold
MIN_ENERGY_THRESHOLD = 15.0       # absolute threshold floor
START_SPEECH_BLOCKS = 2           # consecutive hot blocks = speech onset
PRE_ROLL_BLOCKS = 4               # buffered blocks prepended to recording
BLOCK_DURATION = 0.05             # 50 ms per block (was 100 ms)

# Show per-block energy bars only if you manually enable this (too noisy for normal debug mode)
DEBUG_ENERGY: bool = False

# ── Module-level state (populated lazily on first listen() call) ─────────────
_input_device = None
_energy_threshold: float = MIN_ENERGY_THRESHOLD
_calibrated: bool = False


# ── Device resolution ────────────────────────────────────────────────────────

def _resolve_input_device() -> int:
    requested = settings.microphone_device
    devices = sd.query_devices()

    if requested not in (None, ""):
        # 1. Try treating requested as a numeric device index
        try:
            index = int(str(requested))
            info = sd.query_devices(index)
            if info.get("max_input_channels", 0) > 0:
                print(f"[STT] Using configured mic #{index}: {info['name']}")
                return index
        except (ValueError, sd.PortAudioError, TypeError):
            pass
        # 2. Try name substring match
        needle = str(requested).lower()
        for i, info in enumerate(devices):
            if info.get("max_input_channels", 0) > 0 and needle in info["name"].lower():
                print(f"[STT] Using configured mic #{i}: {info['name']}")
                return i
        print(f"[STT] Configured mic not found: {requested!r}. Falling back.")

    # 3. System default input
    try:
        default_idx = sd.default.device[0]
        if default_idx is not None and default_idx >= 0:
            info = sd.query_devices(default_idx)
            if info.get("max_input_channels", 0) > 0:
                print(f"[STT] Using system default mic #{default_idx}: {info['name']}")
                return default_idx
    except Exception:
        pass

    # 4. First available input device
    for i, info in enumerate(devices):
        if info.get("max_input_channels", 0) > 0:
            print(f"[STT] Using first available mic #{i}: {info['name']}")
            return i

    raise RuntimeError(
        "No input microphone found. Check your audio devices with:\n"
        "  python -c \"import sounddevice as sd; print(sd.query_devices())\""
    )


# ── Calibration ──────────────────────────────────────────────────────────────

def _calibrate() -> float:
    """Sample ~0.8 s of ambient audio and compute the speech-detection threshold."""
    print("[STT] Calibrating microphone — please stay quiet for a moment...")
    try:
        n_frames = int(SAMPLE_RATE * 0.8)
        audio = sd.rec(
            n_frames,
            samplerate=SAMPLE_RATE,
            channels=CHANNELS,
            dtype=DTYPE,
            device=_input_device,
        )
        sd.wait()
        ambient = _rms(audio)
        threshold = max(MIN_ENERGY_THRESHOLD, ambient * ENERGY_MULTIPLIER)
        print(f"[STT] Ambient RMS: {ambient:.1f} | Threshold: {threshold:.1f}")
        print("[STT] Calibration done. Ready to listen.")
        return threshold
    except Exception as exc:
        print(f"[STT] Calibration failed ({exc}). Using floor {MIN_ENERGY_THRESHOLD}.")
        return MIN_ENERGY_THRESHOLD


def _ensure_ready() -> None:
    """Lazy initialisation — called once on the first listen() invocation."""
    global _input_device, _energy_threshold, _calibrated
    if _calibrated:
        return
    _input_device = _resolve_input_device()
    _energy_threshold = _calibrate()
    _calibrated = True


# ── RMS helper ───────────────────────────────────────────────────────────────

def _rms(audio: np.ndarray) -> float:
    if audio.size == 0:
        return 0.0
    s = audio.astype(np.float32)
    return float(np.sqrt(np.mean(s * s)))


# ── Recording ────────────────────────────────────────────────────────────────

def _record_command() -> bytes:
    """
    Record one voice command using local voice-activity detection.
    Returns raw PCM bytes (int16, 16 kHz, mono) or b"" on timeout/silence.
    """
    block_size = int(SAMPLE_RATE * BLOCK_DURATION)
    frames: list[np.ndarray] = []
    pre_roll: list[np.ndarray] = []
    speech_started = False
    started_at = time.monotonic()
    last_voice_at = started_at
    hot_blocks = 0
    max_energy = 0.0

    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=CHANNELS,
        dtype=DTYPE,
        blocksize=block_size,
        device=_input_device,
        latency="low",
    ) as stream:
        while True:
            now = time.monotonic()

            # Timeout: speech never started
            if not speech_started and now - started_at > COMMAND_TIMEOUT_SECONDS:
                print(
                    f"[STT] Timeout — no speech detected. "
                    f"Max energy: {max_energy:.1f} | Threshold: {_energy_threshold:.1f}"
                )
                if max_energy < _energy_threshold:
                    print(
                        "[STT] Your voice energy is below threshold. "
                        "Try setting debug_mode=true in config.json to see live energy."
                    )
                return b""

            # Phrase too long
            if speech_started and now - started_at > PHRASE_TIME_LIMIT_SECONDS:
                break

            block, overflowed = stream.read(block_size)
            # overflowed just means a few samples were dropped; non-fatal

            energy = _rms(block)
            max_energy = max(max_energy, energy)

            if DEBUG_ENERGY:
                bar = "#" * min(40, int(energy / 10))
                marker = "▶" if energy >= _energy_threshold else " "
                print(f"[ENERGY] {energy:6.1f} {marker} {bar}")

            if energy >= _energy_threshold:
                hot_blocks += 1
                last_voice_at = now
            else:
                hot_blocks = 0

            # Maintain pre-roll buffer (prepended to recording at onset)
            if not speech_started:
                pre_roll.append(block.copy())
                if len(pre_roll) > PRE_ROLL_BLOCKS:
                    pre_roll.pop(0)

            # Speech onset: enough consecutive hot blocks
            if not speech_started and hot_blocks >= START_SPEECH_BLOCKS:
                speech_started = True
                frames.extend(pre_roll)
                pre_roll.clear()
                print(f"[STT] Speech detected (energy: {energy:.1f})")

            if speech_started:
                frames.append(block.copy())
                # End of utterance: silence long enough
                if now - last_voice_at >= SILENCE_SECONDS:
                    break

    if not frames:
        return b""

    audio = np.concatenate(frames, axis=0)
    return audio.tobytes()


# ── Public interface ──────────────────────────────────────────────────────────

def listen() -> str:
    """
    Capture one voice command after wake activation.

    MUST NOT be called for passive idle listening — only after the local wake
    gate activates the command window.  May call Google STT (cloud).
    """
    if is_currently_speaking():
        print("[STT] Skipping — TTS is still speaking")
        return ""

    _ensure_ready()  # lazy init on first call

    print("Listening...")

    try:
        raw_audio = _record_command()
    except Exception as exc:
        print(f"[STT ERROR] Microphone capture failed: {exc}")
        return ""

    if not raw_audio:
        return ""

    # int16 = 2 bytes per sample — this must match DTYPE above
    audio_data = sr.AudioData(raw_audio, SAMPLE_RATE, 2)

    try:
        text = recognizer.recognize_google(audio_data)
        print(f"You: {text}")
        return text.lower()
    except sr.UnknownValueError:
        print("[STT] Could not understand audio")
        return ""
    except sr.RequestError as exc:
        print(f"[STT ERROR] Google STT failed: {exc}")
        return ""