import asyncio
import contextlib

from voice import db
from voice.agent import FALLBACK, REPROMPT, Agent, Say, Transfer
from voice.llm import ScriptedLLM
from voice.sentences import SentenceBuffer
from voice.speech.audio import pcm16_to_ulaw


def collect(agent, text, confidence=1.0):
    async def go():
        return [e async for e in agent.respond(text, confidence)]

    return asyncio.run(go())


def test_sentences_split_as_they_stream():
    buffer = SentenceBuffer()
    assert buffer.feed("Hi there. We open at 9") == ["Hi there."]
    assert buffer.feed(".30 a.m. daily. Bye") == ["We open at 9.30 a.m. daily."]
    assert buffer.flush() == ["Bye"]


def test_tool_result_is_fed_back_to_the_model(toolbox):
    llm = ScriptedLLM([[("get_business_info", {})], "We open at nine. Anything else?"])
    events = collect(Agent(llm, toolbox), "When do you open?")
    assert events == [Say("We open at nine."), Say("Anything else?")]
    assert llm.requests[1][-1]["role"] == "tool"
    assert "Maple Street" in llm.requests[1][-1]["content"]


def test_low_confidence_reprompts_then_transfers(toolbox):
    agent = Agent(ScriptedLLM([]), toolbox)
    assert collect(agent, "mmph", 0.2) == [Say(REPROMPT)]
    events = collect(agent, "grr", 0.2)
    assert events[0] == Say(FALLBACK)
    assert isinstance(events[1], Transfer)
    assert toolbox.transfer_reason


def test_slow_model_falls_back(toolbox):
    agent = Agent(ScriptedLLM(["too late"], delay_s=1), toolbox, timeout_s=0.05)
    events = collect(agent, "hello")
    assert events == [Say(FALLBACK), Transfer("language model timed out")]


def test_model_error_falls_back(toolbox):
    events = collect(Agent(ScriptedLLM([]), toolbox), "hello")
    assert events == [Say(FALLBACK), Transfer("language model error")]


def test_runaway_tool_loop_falls_back(toolbox):
    agent = Agent(ScriptedLLM([[("get_business_info", {})]] * 10), toolbox)
    assert isinstance(collect(agent, "hello")[-1], Transfer)


def test_interrupted_reply_keeps_only_what_was_said(toolbox):
    agent = Agent(ScriptedLLM(["First sentence. Second sentence. Third."]), toolbox)

    async def go():
        async with contextlib.aclosing(agent.respond("hi")) as events:
            async for _ in events:
                break

    asyncio.run(go())
    assert agent.messages[-1] == {"role": "assistant", "content": "First sentence."}


def test_outcome_is_derived_from_saved_records(engine, toolbox):
    assert db.end_call(engine, toolbox.call_id) == "abandoned"
    db.add_turn(engine, toolbox.call_id, "caller", "hi")
    assert db.end_call(engine, toolbox.call_id) == "info"
    assert db.end_call(engine, toolbox.call_id, "angry") == "transferred"


def test_ulaw_encoding_known_values():
    from array import array

    assert pcm16_to_ulaw(array("h", [0, 32767, -32768])) == bytes([0xFF, 0x80, 0x00])
