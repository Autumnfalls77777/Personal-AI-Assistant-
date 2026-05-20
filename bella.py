from kokoro import KPipeline
import sounddevice as sd
import numpy as np
import asyncio
import threading
import warnings
import os
from friday.runtime_state import speaking_state

# Suppress all warnings for cleaner output
warnings.filterwarnings("ignore")
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"  # Suppress TensorFlow logs if any

# English pipeline
pipeline = KPipeline(lang_code='en-us')
print("[TTS] Kokoro initialized")

VOICE = "af_heart"

# Global flag for interrupt
interrupt_flag = threading.Event()
playing_stream = None
tts_lock = asyncio.Lock()

async def speak(text):
    global playing_stream
    
    if not text:
        return

    async with tts_lock:
        interrupt_flag.clear()
        
        try:
            print(f"[TTS] Speaking: {text}")
            print("[TTS] speaking started")

            # Lock microphone capture during generation and playback so Friday never
            # transcribes its own voice or recursively wakes itself.
            with speaking_state():
                generator = pipeline(
                    text,
                    voice=VOICE
                )

                audio_chunks = []
                for _, _, audio in generator:
                    audio_chunks.append(audio)

                if audio_chunks:
                    full_audio = np.concatenate(audio_chunks)
                    playing_stream = sd.play(full_audio, 24000)
                    await asyncio.to_thread(sd.wait)

        except Exception as e:
            print(f"[TTS Error] {e}")
        finally:
            playing_stream = None
            print("[TTS] speaking stopped")
