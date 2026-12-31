#!/usr/bin/env python3
"""Transcribe a voice file with local faster-whisper base model.

Telegram voice notes are .ogg/Opus; faster-whisper's PyAV decoder can fail
on them (metadata_errors), so non-WAV input is first converted to 16 kHz
mono WAV with ffmpeg, then transcribed from a NumPy array.
"""
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, "")
from faster_whisper import WhisperModel


def to_wav16k(path):
    fd, wav = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", path,
         "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", wav],
        check=True)
    return wav


def main():
    path = sys.argv[1]
    model = WhisperModel("base", device="cpu", compute_type="int8",
                         cpu_threads=2, num_workers=1,
                         download_root="models")
    wav = None
    try:
        # Fast path: decode the .ogg directly; ffmpeg conversion is
        # only a fallback if PyAV chokes on it.
        source = path
        try:
            segments, _info = model.transcribe(
                source, language=os.environ.get("WHISPER_LANGUAGE") or "fa", vad_filter=True, beam_size=1,
                best_of=1, condition_on_previous_text=False,
                without_timestamps=True)
            print("".join(s.text for s in segments).strip())
        except Exception:
            # Fallback: decode WAV ourselves and pass a NumPy array.
            import wave
            import numpy as np
            if wav is None:
                wav = to_wav16k(path)
            with wave.open(wav, "rb") as w:
                frames = w.readframes(w.getnframes())
            audio = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
            segments, _info = model.transcribe(
                audio, language=os.environ.get("WHISPER_LANGUAGE") or "fa", vad_filter=True, beam_size=1,
                best_of=1, condition_on_previous_text=False,
                without_timestamps=True)
            print("".join(s.text for s in segments).strip())
    finally:
        if wav and os.path.exists(wav):
            os.unlink(wav)


if __name__ == "__main__":
    main()
