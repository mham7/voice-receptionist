"""Talk to the agent without a phone.

python -m voice.simulate                      # interactive text
python -m voice.simulate --offline            # no API keys needed (limited demo model)
python -m voice.simulate --text "When are you open?" --text "Bye"
python -m voice.simulate --wav question.wav   # transcribed with your STT provider
"""

import argparse
import asyncio
import logging
import sys
import time
import uuid
from collections.abc import AsyncIterator

from voice import db
from voice.agent import Agent, Say, Transfer
from voice.config import Settings, get_settings, load_business
from voice.llm import LLM, DemoLLM, OpenAILLM
from voice.speech.audio import wav_to_ulaw8k
from voice.speech.base import Transcript
from voice.speech.deepgram import DeepgramSTT
from voice.speech.factory import make_stt
from voice.tools import ToolBox

FRAME = 160  # 20 ms of 8 kHz mu-law
SILENCE = b"\xff" * FRAME


async def transcribe(settings: Settings, path: str) -> Transcript:
    """Stream a WAV through the live STT provider at real-time pace, like a call."""
    stt = make_stt(settings)
    audio = wav_to_ulaw8k(path) + SILENCE * 100
    await stt.start()

    async def feed() -> None:
        for i in range(0, len(audio), FRAME):
            await stt.send(audio[i : i + FRAME])
            await asyncio.sleep(0.02)
        if isinstance(stt, DeepgramSTT):
            await stt.finish()

    finals: list[Transcript] = []

    async def collect() -> None:
        async for t in stt.events():
            if t.is_final:
                finals.append(t)

    try:
        await asyncio.wait_for(asyncio.gather(feed(), collect()), len(audio) / 8000 + 15)
    finally:
        await stt.close()
    if not finals:
        return Transcript("", 0.0, True)
    return Transcript(
        " ".join(t.text for t in finals), sum(t.confidence for t in finals) / len(finals), True
    )


async def inputs(args: argparse.Namespace, settings: Settings) -> AsyncIterator[Transcript]:
    if args.wav:
        for path in args.wav:
            heard = await transcribe(settings, path)
            print(f"you  > {heard.text}  (confidence {heard.confidence:.2f})")
            yield heard
    elif args.text:
        for text in args.text:
            print(f"you  > {text}")
            yield Transcript(text, 1.0, True)
    else:
        while True:
            try:
                text = (await asyncio.to_thread(input, "you  > ")).strip()
            except EOFError:
                return
            if text in ("quit", "exit"):
                return
            if text:
                yield Transcript(text, 1.0, True)


async def run(args: argparse.Namespace) -> None:
    settings = get_settings()
    biz = load_business(settings.business_config)
    engine = db.make_engine(settings.database_url)
    llm: LLM
    if args.offline:
        llm = DemoLLM()
    elif not settings.llm_api_key.get_secret_value() and "openai.com" in settings.llm_base_url:
        sys.exit("LLM_API_KEY is not set. Add it to .env, or run with --offline.")
    else:
        llm = OpenAILLM(settings)

    call_id = db.start_call(engine, f"sim-{uuid.uuid4().hex[:12]}", "sim")
    toolbox = ToolBox(engine, biz, call_id)
    agent = Agent(
        llm,
        toolbox,
        timeout_s=settings.llm_timeout_s,
        min_confidence=settings.stt_min_confidence,
        max_low_confidence=settings.max_low_confidence,
    )
    db.add_turn(engine, call_id, "agent", agent.greeting)
    print(f"agent> {agent.greeting}")
    try:
        async for heard in inputs(args, settings):
            db.add_turn(engine, call_id, "caller", heard.text, confidence=heard.confidence)
            started = time.monotonic()
            said: list[str] = []
            transferred = False
            async for event in agent.respond(heard.text, heard.confidence):
                if isinstance(event, Say):
                    said.append(event.text)
                    print(f"agent> {event.text}")
                elif isinstance(event, Transfer):
                    transferred = True
                    print(f"[transfer to {biz.handoff_phone}: {event.reason}]")
            total = int((time.monotonic() - started) * 1000)
            db.add_turn(
                engine,
                call_id,
                "agent",
                " ".join(said),
                llm_first_token_ms=agent.llm_first_token_ms,
                total_ms=total,
            )
            print(f"       ({total} ms)")
            if transferred:
                break
    finally:
        outcome = db.end_call(engine, call_id, toolbox.transfer_reason)
        print(f"[call {call_id} ended: {outcome}]")


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate a call to the receptionist.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--text", action="append", help="caller line (repeatable)")
    source.add_argument("--wav", action="append", help="16-bit PCM WAV file (repeatable)")
    parser.add_argument("--offline", action="store_true", help="demo model, no API key")
    logging.basicConfig(level=logging.WARNING)
    try:
        asyncio.run(run(parser.parse_args()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
