from collections.abc import AsyncIterator

import httpx

from voice.config import Settings
from voice.speech.audio import pcm24k_to_ulaw8k

_TIMEOUT = httpx.Timeout(8.0, connect=3.0)


class ElevenLabsTTS:
    def __init__(self, settings: Settings) -> None:
        key = settings.elevenlabs_api_key.get_secret_value()
        if not key:
            raise RuntimeError("ELEVENLABS_API_KEY is not set")
        self.url = (
            f"https://api.elevenlabs.io/v1/text-to-speech/{settings.elevenlabs_voice_id}/stream"
        )
        self.model = settings.elevenlabs_model
        self.client = httpx.AsyncClient(headers={"xi-api-key": key}, timeout=_TIMEOUT)

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        async with self.client.stream(
            "POST",
            self.url,
            params={"output_format": "ulaw_8000"},
            json={"text": text, "model_id": self.model},
        ) as response:
            response.raise_for_status()
            async for chunk in response.aiter_bytes(1600):  # 200 ms of audio
                yield chunk


class OpenAITTS:
    def __init__(self, settings: Settings) -> None:
        key = settings.openai_api_key.get_secret_value()
        if not key:
            raise RuntimeError("OPENAI_API_KEY is not set")
        self.model = settings.openai_tts_model
        self.voice = settings.openai_tts_voice
        self.client = httpx.AsyncClient(
            headers={"Authorization": f"Bearer {key}"}, timeout=_TIMEOUT
        )

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        body = {"model": self.model, "voice": self.voice, "input": text, "response_format": "pcm"}
        async with self.client.stream(
            "POST", "https://api.openai.com/v1/audio/speech", json=body
        ) as response:
            response.raise_for_status()
            pending = b""
            async for chunk in response.aiter_bytes(4800):
                pending += chunk
                usable = len(pending) - len(pending) % 6
                if usable:
                    yield pcm24k_to_ulaw8k(pending[:usable])
                    pending = pending[usable:]
