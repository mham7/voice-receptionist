"""One conversation: caller text in, sentences (and maybe a transfer) out.

The same class drives phone calls, the simulator and the eval.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

from voice.llm import LLM, TextDelta, ToolRequest
from voice.sentences import SentenceBuffer
from voice.tools import ToolBox, tool_specs

log = logging.getLogger(__name__)

FALLBACK = "Sorry, let me connect you to someone."
REPROMPT = "Sorry, I didn't catch that. Could you say it again?"
HANDOFF = "Okay, let me connect you to someone."
MAX_TOOL_ROUNDS = 5


@dataclass
class Say:
    text: str


@dataclass
class Transfer:
    reason: str


AgentEvent = Say | Transfer


def system_prompt(toolbox: ToolBox) -> str:
    biz, now = toolbox.biz, toolbox.now()
    services = ", ".join(f"{s.name} (id {s.id})" for s in biz.services)
    return f"""You are the phone receptionist for {biz.name}. Your words are read aloud.
Tone: {biz.tone}
Current local date and time: {now:%A %Y-%m-%d %H:%M}.
Services: {services}.

Rules:
- Use get_business_info for hours, prices, address and policies. Do not answer from memory.
- Never state or imply a time is free unless check_availability returned it in this call.
- Before create_booking, collect name, phone, service and time, read them back, and get a yes.
- Only say a booking or message is saved after the tool returns ok. If it fails, say so.
- If the caller asks for a person, is angry and not calming down, or needs something you cannot
  do (refunds, complaints, emergencies), use transfer_to_human.
- You only speak English. If the caller uses another language, say so simply, then offer to take
  a message or transfer them.
- Politely decline anything unrelated to this business.
- Plain spoken sentences. No lists, markdown or emoji."""


class Agent:
    def __init__(
        self,
        llm: LLM,
        toolbox: ToolBox,
        *,
        timeout_s: float = 6.0,
        min_confidence: float = 0.55,
        max_low_confidence: int = 2,
    ) -> None:
        self.llm = llm
        self.toolbox = toolbox
        self.timeout_s = timeout_s
        self.min_confidence = min_confidence
        self.max_low_confidence = max_low_confidence
        self.low_confidence_streak = 0
        self.llm_first_token_ms: int | None = None
        self.messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt(toolbox)},
            {"role": "assistant", "content": toolbox.biz.greeting},
        ]

    @property
    def greeting(self) -> str:
        return self.toolbox.biz.greeting

    async def respond(self, text: str, confidence: float = 1.0) -> AsyncIterator[AgentEvent]:
        self.llm_first_token_ms = None
        if confidence < self.min_confidence:
            self.low_confidence_streak += 1
            if self.low_confidence_streak >= self.max_low_confidence:
                for event in self._fallback("could not understand the caller"):
                    yield event
            else:
                self.messages.append({"role": "assistant", "content": REPROMPT})
                yield Say(REPROMPT)
            return
        self.low_confidence_streak = 0
        self.messages.append({"role": "user", "content": text})

        started = time.monotonic()
        for _ in range(MAX_TOOL_ROUNDS):
            buffer = SentenceBuffer()
            said: list[str] = []
            requests: list[ToolRequest] = []
            recorded = False
            failure = ""
            stream = self.llm.stream(self.messages, tool_specs())
            try:
                while True:
                    try:
                        # Timeout per chunk: catches a model that never starts or stalls midway.
                        chunk = await asyncio.wait_for(anext(stream), self.timeout_s)
                    except StopAsyncIteration:
                        break
                    except TimeoutError:
                        failure = "language model timed out"
                        break
                    except Exception:
                        # Any provider failure must end in a handoff, never in silence.
                        log.exception("llm request failed")
                        failure = "language model error"
                        break
                    if self.llm_first_token_ms is None:
                        self.llm_first_token_ms = int((time.monotonic() - started) * 1000)
                    if isinstance(chunk, TextDelta):
                        for sentence in buffer.feed(chunk.text):
                            said.append(sentence)
                            yield Say(sentence)
                    else:
                        requests.append(chunk)
                if not failure:
                    for sentence in buffer.flush():
                        said.append(sentence)
                        yield Say(sentence)
                    if requests:
                        self._run_tools(" ".join(said), requests)
                        recorded = True
            finally:
                # Also runs on barge-in, so history holds what the caller actually heard.
                if not recorded and said:
                    self.messages.append({"role": "assistant", "content": " ".join(said)})

            if failure:
                for fallback_event in self._fallback(failure):
                    yield fallback_event
                return
            if self.toolbox.transfer_reason:
                self.messages.append({"role": "assistant", "content": HANDOFF})
                yield Say(HANDOFF)
                yield Transfer(self.toolbox.transfer_reason)
                return
            if not requests:
                if not said:
                    for fallback_event in self._fallback("language model returned nothing"):
                        yield fallback_event
                return

        for fallback_event in self._fallback("too many tool calls in one turn"):
            yield fallback_event

    def _run_tools(self, text: str, requests: list[ToolRequest]) -> None:
        # No await in here: a barge-in can't leave a tool call without its result in history.
        # ponytail: sync DB calls on the event loop; move to a thread if calls overlap heavily.
        self.messages.append(
            {
                "role": "assistant",
                "content": text or None,
                "tool_calls": [
                    {
                        "id": r.id,
                        "type": "function",
                        "function": {"name": r.name, "arguments": r.arguments},
                    }
                    for r in requests
                ],
            }
        )
        for r in requests:
            result = self.toolbox.execute(r.name, r.arguments)
            self.messages.append(
                {"role": "tool", "tool_call_id": r.id, "content": json.dumps(result)}
            )

    def _fallback(self, reason: str) -> list[AgentEvent]:
        self.toolbox.execute("transfer_to_human", json.dumps({"reason": reason}))
        self.messages.append({"role": "assistant", "content": FALLBACK})
        return [Say(FALLBACK), Transfer(reason)]
