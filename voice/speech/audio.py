"""G.711 mu-law conversion (the stdlib audioop module is gone in Python 3.13)."""

import sys
import wave
from array import array
from pathlib import Path

_BIAS = 0x84
_CLIP = 32635


def _encode_sample(sample: int) -> int:
    sign = 0x80 if sample < 0 else 0
    magnitude = min(abs(sample), _CLIP) + _BIAS
    exponent = magnitude.bit_length() - 8
    mantissa = (magnitude >> (exponent + 3)) & 0x0F
    return ~(sign | (exponent << 4) | mantissa) & 0xFF


def pcm16_to_ulaw(samples: "array[int]") -> bytes:
    return bytes(_encode_sample(s) for s in samples)


def _pcm16(data: bytes) -> "array[int]":
    samples = array("h")
    samples.frombytes(data)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples


def pcm24k_to_ulaw8k(data: bytes) -> bytes:
    """Downsample 3:1 by averaging. `data` length must be a multiple of 6 bytes."""
    s = _pcm16(data)
    return bytes(_encode_sample((s[i] + s[i + 1] + s[i + 2]) // 3) for i in range(0, len(s), 3))


def wav_to_ulaw8k(path: str | Path) -> bytes:
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError("WAV must be 16-bit PCM")
        rate, channels = wav.getframerate(), wav.getnchannels()
        samples = _pcm16(wav.readframes(wav.getnframes()))[::channels]
    count = int(len(samples) * 8000 / rate)
    return bytes(_encode_sample(samples[int(i * rate / 8000)]) for i in range(count))
