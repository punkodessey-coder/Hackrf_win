import wave
import numpy as np
from pathlib import Path

def iq_to_wav(src: Path, dst: Path, rate: int):
    raw = np.fromfile(src, dtype=np.int8)
    raw = raw[:len(raw)//2*2].reshape(-1, 2).astype(np.int16)
    with wave.open(str(dst), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((raw * 256).astype("<i2").tobytes())

def wav_to_iq(src: Path, dst: Path):
    with wave.open(str(src), "rb") as w:
        if w.getnchannels() != 2 or w.getsampwidth() != 2:
            raise ValueError("Expected stereo 16-bit I/Q WAV.")
        rate = w.getframerate()
        raw = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
        np.clip(np.round(raw / 256), -128, 127).astype(np.int8).tofile(dst)
        return rate
