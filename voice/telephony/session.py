"""One live phone call: Twilio audio -> STT -> agent -> TTS -> Twilio audio, with barge-in."""

import asyncio
import base64
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import Engine

from voice import db
from voice.agent import FALLBACK, Agent, Say, Transfer
from voice.speech.base import STT, TTS

log = logging.getLogger(__name__)

BARGE_IN_MIN_CHARS = 3  # ignore coughs and one-letter noise
PLAYBACK_WAIT_S = 10.0

SendJson = Callable[[dict[str, Any]], Awaitable[None]]
# Called with the text Twilio should speak before dialling ("" if we already said it).
DoTransfer = Callable[[str], Awaitable[None]]


class CallSession:
    def __init__(
        self,
        *,
        stream_sid: str,
        call_id: int,
        agent: Agent,
        stt: STT,
        tts: TTS,
        engine: Engine,
        send_json: SendJson,
        transfer: DoTransfer,
    ) -> None:
        self.stream_sid = stream_sid
        self.call_id = call_id
        self.agent = agent
        self.stt = stt
        self.tts = tts
        self.engine = engine
        self.send_json = send_json
        self.transfer = transfer
        self.reply: asyncio.Task[None] | None = None
        self.pending_marks: set[str] = set()
        self.played = asyncio.Event()
        self.played.set()
        self.mark_count = 0
        self.transferring = False

    @property
    def speaking(self) -> bool:
        return bool(self.pending_marks) or (self.reply is not None and not self.reply.done())

    async def run(self, receive_json: Callable[[], Awaitable[dict[str, Any]]]) -> None:
        listener: asyncio.Task[None] | None = None
        try:
            try:
                await asyncio.wait_for(self.stt.start(), 5)
            except Exception:
                log.exception("speech-to-text unavailable")
                await self._hand_off("speech-to-text unavailable", FALLBACK)
                return
            self.reply = asyncio.create_task(self._greet())
            listener = asyncio.create_task(self._listen())
            while True:
                message = await receive_json()
                event = message.get("event")
                if event == "media":
                    # If STT has dropped, _listen is already handing the call off.
                    with contextlib.suppress(Exception):
                        await self.stt.send(base64.b64decode(message["media"]["payload"]))
                elif event == "mark":
                    self.pending_marks.discard(message["mark"]["name"])
                    if not self.pending_marks:
                        self.played.set()
                elif event == "stop":
                    break
        finally:
            for task in (listener, self.reply):
                if task:
                    task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await task
            with contextlib.suppress(Exception):
                await self.stt.close()
            db.end_call(self.engine, self.call_id, self.agent.toolbox.transfer_reason)

    async def _listen(self) -> None:
        try:
            async for transcript in self.stt.events():
                # Once a handoff is decided, the caller talking over it must not cancel it.
                if self.transferring or self.agent.toolbox.transfer_reason:
                    continue
                if self.speaking and len(transcript.text.strip()) >= BARGE_IN_MIN_CHARS:
                    await self._interrupt()
                if transcript.is_final and transcript.text.strip():
                    await self._interrupt()
                    self.reply = asyncio.create_task(
                        self._respond(transcript.text, transcript.confidence)
                    )
        except Exception:
            log.exception("speech-to-text stream failed")
        # Reaching here means STT ended while the call is still up: we are deaf.
        if not self.transferring:
            await self._hand_off("speech-to-text disconnected", FALLBACK)

    async def _interrupt(self) -> None:
        if not self.speaking:
            return
        if self.reply and not self.reply.done():
            self.reply.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.reply
        await self.send_json({"event": "clear", "streamSid": self.stream_sid})
        self.pending_marks.clear()
        self.played.set()

    async def _greet(self) -> None:
        db.add_turn(self.engine, self.call_id, "agent", self.agent.greeting)
        try:
            await self._speak(self.agent.greeting)
        except Exception:
            log.exception("text-to-speech failed")
            await self._hand_off("text-to-speech failed", FALLBACK)

    async def _speak(self, text: str, on_first_audio: Callable[[], None] | None = None) -> None:
        chunks = self.tts.synthesize(text)
        async with contextlib.aclosing(chunks):  # type: ignore[type-var]
            while True:
                try:
                    chunk = await asyncio.wait_for(anext(chunks), self.agent.timeout_s)
                except StopAsyncIteration:
                    break
                await self.send_json(
                    {
                        "event": "media",
                        "streamSid": self.stream_sid,
                        "media": {"payload": base64.b64encode(chunk).decode()},
                    }
                )
                if on_first_audio:
                    on_first_audio()
                    on_first_audio = None
        # Twilio echoes the mark once the audio before it has played.
        self.mark_count += 1
        name = f"m{self.mark_count}"
        self.pending_marks.add(name)
        self.played.clear()
        await self.send_json(
            {"event": "mark", "streamSid": self.stream_sid, "mark": {"name": name}}
        )

    async def _respond(self, text: str, confidence: float) -> None:
        started = time.monotonic()

        def elapsed_ms() -> int:
            return int((time.monotonic() - started) * 1000)

        db.add_turn(self.engine, self.call_id, "caller", text, confidence=confidence)
        spoken: list[str] = []
        first_audio: list[int] = []
        transfer: Transfer | None = None
        tts_failed = False
        interrupted = False
        try:
            async with contextlib.aclosing(
                self.agent.respond(text, confidence)  # type: ignore[type-var]
            ) as events:
                async for event in events:
                    if isinstance(event, Say):
                        spoken.append(event.text)
                        try:
                            await self._speak(
                                event.text,
                                None if first_audio else lambda: first_audio.append(elapsed_ms()),
                            )
                        except Exception:
                            log.exception("text-to-speech failed")
                            tts_failed = True
                            break
                    else:
                        transfer = event
        except asyncio.CancelledError:
            interrupted = True
            raise
        finally:
            if spoken:
                db.add_turn(
                    self.engine,
                    self.call_id,
                    "agent",
                    " ".join(spoken),
                    llm_first_token_ms=self.agent.llm_first_token_ms,
                    first_audio_ms=first_audio[0] if first_audio else None,
                    total_ms=elapsed_ms(),
                    interrupted=interrupted,
                )
        if tts_failed:
            await self._hand_off("text-to-speech failed", FALLBACK)
        elif transfer:
            self.transferring = True
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.played.wait(), PLAYBACK_WAIT_S)
            await self._hand_off(transfer.reason, "")

    async def _hand_off(self, reason: str, say: str) -> None:
        self.transferring = True
        toolbox = self.agent.toolbox
        if not toolbox.transfer_reason:
            toolbox.execute("transfer_to_human", json.dumps({"reason": reason}))
        try:
            await self.transfer(say)
        except Exception:
            log.exception("call transfer failed", extra={"call_id": self.call_id})
