from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol

# All audio crossing these interfaces is G.711 mu-law, 8 kHz, mono (what Twilio sends).


@dataclass
class Transcript:
    text: str
    confidence: float
    is_final: bool  # True once the caller has finished their utterance


class STT(Protocol):
    async def start(self) -> None: ...
    async def send(self, audio: bytes) -> None: ...
    def events(self) -> AsyncIterator[Transcript]: ...
    async def close(self) -> None: ...


class TTS(Protocol):
    def synthesize(self, text: str) -> AsyncIterator[bytes]: ...
