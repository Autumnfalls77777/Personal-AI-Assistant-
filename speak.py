"""Compatibility wrapper for the single Friday TTS pipeline.

Kokoro in bella.py is the only active TTS engine. Keeping this module as a thin
wrapper prevents older imports from accidentally using a second playback stack.
"""

from bella import speak
