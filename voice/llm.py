"""LLM interface plus three implementations: real, scripted (tests/eval) and a keyless demo."""

import asyncio
import json
import re
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from openai import AsyncOpenAI

from voice.config import Settings


@dataclass
class TextDelta:
    text: str


@dataclass
class ToolRequest:
    id: str
    name: str
    arguments: str


LLMEvent = TextDelta | ToolRequest


class LLM(Protocol):
    def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[LLMEvent]: ...


class OpenAILLM:
    """Any OpenAI-compatible chat completions endpoint with streaming tool calls."""

    def __init__(self, settings: Settings) -> None:
        self.client = AsyncOpenAI(
            base_url=settings.llm_base_url,
            api_key=settings.llm_api_key.get_secret_value() or "not-needed",
            timeout=settings.llm_timeout_s * 2,
            max_retries=0,
        )
        self.model = settings.llm_model

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[LLMEvent]:
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=messages,  # type: ignore[arg-type]
            tools=tools,  # type: ignore[arg-type]
            temperature=0.2,
            max_tokens=300,
            stream=True,
        )
        calls: dict[int, ToolRequest] = {}
        async with response:  # type: ignore[union-attr]
            async for chunk in response:  # type: ignore[union-attr]
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta
                if delta.content:
                    yield TextDelta(delta.content)
                for part in delta.tool_calls or []:
                    call = calls.setdefault(part.index, ToolRequest("", "", ""))
                    call.id = part.id or call.id
                    if part.function:
                        call.name += part.function.name or ""
                        call.arguments += part.function.arguments or ""
        for index, call in sorted(calls.items()):
            call.id = call.id or f"call_{index}"
            yield call


# A step is what the model "says" for one request: text, or a list of (tool, arguments).
Step = str | list[tuple[str, dict[str, Any]]]


class ScriptedLLM:
    """Replays fixed steps. Tests the pipeline and guardrails, not model quality."""

    def __init__(self, steps: Sequence[Step], delay_s: float = 0.0) -> None:
        self.steps = list(steps)
        self.delay_s = delay_s
        self.requests: list[list[dict[str, Any]]] = []

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[LLMEvent]:
        self.requests.append(list(messages))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if not self.steps:
            raise RuntimeError("script exhausted")
        step = self.steps.pop(0)
        if isinstance(step, str):
            for word in re.findall(r"\S+\s*", step):
                yield TextDelta(word)
        else:
            for i, (name, args) in enumerate(step):
                yield ToolRequest(f"call_{len(self.requests)}_{i}", name, json.dumps(args))


class DemoLLM:
    """Keyword matcher so the simulator runs with no API key. It cannot book appointments."""

    async def stream(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]
    ) -> AsyncIterator[LLMEvent]:
        last = messages[-1]
        if last["role"] == "tool":
            result = json.loads(last["content"])
            if "hours" in result:
                hours = ", ".join(f"{d} {h}" for d, h in result["hours"].items())
                yield TextDelta(f"Our hours are: {hours}. Anything else?")
            else:
                yield TextDelta("Done. Anything else?")
            return
        said = last["content"].lower()
        if re.search(r"\b(human|person|someone|manager)\b", said):
            args = json.dumps({"reason": "caller asked for a person"})
            yield ToolRequest("demo_1", "transfer_to_human", args)
        elif re.search(r"\b(hours?|open|price|cost|where|address|parking)\b", said):
            yield ToolRequest("demo_2", "get_business_info", "{}")
        else:
            yield TextDelta(
                "This is demo mode, so I only know opening hours and transfers. "
                "Set LLM_API_KEY for the full agent."
            )
