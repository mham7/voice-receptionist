import json
from collections.abc import AsyncIterator
from urllib.parse import urlencode

import websockets

from voice.config import Settings
from voice.speech.base import Transcript


class DeepgramSTT:
    def __init__(self, settings: Settings) -> None:
        self.key = settings.deepgram_api_key.get_secret_value()
        if not self.key:
            raise RuntimeError("DEEPGRAM_API_KEY is not set")
        query = urlencode(
            {
                "model": settings.deepgram_model,
                "encoding": "mulaw",
                "sample_rate": 8000,
                "channels": 1,
                "punctuate": "true",
                "smart_format": "true",
                "interim_results": "true",
                "endpointing": 300,
                "utterance_end_ms": 1000,
            }
        )
        self.url = f"wss://api.deepgram.com/v1/listen?{query}"
        self.ws: websockets.ClientConnection | None = None

    async def start(self) -> None:
        self.ws = await websockets.connect(
            self.url,
            additional_headers={"Authorization": f"Token {self.key}"},
            open_timeout=5,
        )

    async def send(self, audio: bytes) -> None:
        assert self.ws
        await self.ws.send(audio)

    async def events(self) -> AsyncIterator[Transcript]:
        assert self.ws
        parts: list[tuple[str, float]] = []  # finalised segments of the current utterance

        def utterance() -> Transcript:
            text = " ".join(t for t, _ in parts)
            confidence = sum(c for _, c in parts) / len(parts)
            parts.clear()
            return Transcript(text, confidence, True)

        async for raw in self.ws:
            message = json.loads(raw)
            if message.get("type") == "UtteranceEnd":
                if parts:
                    yield utterance()
                continue
            if message.get("type") != "Results":
                continue
            best = message["channel"]["alternatives"][0]
            text, confidence = best["transcript"], best["confidence"]
            if message.get("is_final"):
                if text:
                    parts.append((text, confidence))
                if message.get("speech_final") and parts:
                    yield utterance()
            elif text:
                yield Transcript(text, confidence, False)
        if parts:
            yield utterance()

    async def close(self) -> None:
        if self.ws:
            try:
                await self.ws.send(json.dumps({"type": "CloseStream"}))
            except websockets.ConnectionClosed:
                pass
            await self.ws.close()

    async def finish(self) -> None:
        """Ask for remaining results; Deepgram then closes the socket. Used by the simulator."""
        assert self.ws
        await self.ws.send(json.dumps({"type": "CloseStream"}))
