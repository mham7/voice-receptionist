from collections.abc import Callable

from voice.config import Settings
from voice.speech.base import STT, TTS
from voice.speech.deepgram import DeepgramSTT
from voice.speech.tts import ElevenLabsTTS, OpenAITTS

STT_PROVIDERS: dict[str, Callable[[Settings], STT]] = {"deepgram": DeepgramSTT}
TTS_PROVIDERS: dict[str, Callable[[Settings], TTS]] = {
    "elevenlabs": ElevenLabsTTS,
    "openai": OpenAITTS,
}


def make_stt(settings: Settings) -> STT:
    if settings.stt_provider not in STT_PROVIDERS:
        raise RuntimeError(f"STT_PROVIDER must be one of {sorted(STT_PROVIDERS)}")
    return STT_PROVIDERS[settings.stt_provider](settings)


def make_tts(settings: Settings) -> TTS:
    if settings.tts_provider not in TTS_PROVIDERS:
        raise RuntimeError(f"TTS_PROVIDER must be one of {sorted(TTS_PROVIDERS)}")
    return TTS_PROVIDERS[settings.tts_provider](settings)
