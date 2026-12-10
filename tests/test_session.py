"""The live call loop with fake audio providers: greeting, barge-in, transfer."""

import asyncio

from sqlmodel import Session, select

from voice.agent import Agent
from voice.llm import ScriptedLLM
from voice.models import Call, Turn
from voice.speech.base import Transcript
from voice.telephony.session import CallSession


class FakeSTT:
    def __init__(self):
        self.queue: asyncio.Queue = asyncio.Queue()

    async def start(self):
        pass

    async def send(self, audio):
        pass

    async def events(self):
        while True:
            yield await self.queue.get()

    async def close(self):
        pass


class FakeTTS:
    def __init__(self, chunk_delay=0.0):
        self.chunk_delay = chunk_delay

    async def synthesize(self, text):
        for _ in range(3):
            await asyncio.sleep(self.chunk_delay)
            yield b"\xff" * 160


def run_call(engine, toolbox, script, drive, tts=None):
    sent: list[dict] = []
    transfers: list[str] = []
    stt = FakeSTT()
    inbox: asyncio.Queue

    async def go():
        nonlocal inbox
        inbox = asyncio.Queue()

        async def send_json(message):
            sent.append(message)
            if message["event"] == "mark":  # pretend Twilio played it instantly
                inbox.put_nowait({"event": "mark", "mark": message["mark"]})

        async def transfer(say):
            transfers.append(say)

        session = CallSession(
            stream_sid="MZ1",
            call_id=toolbox.call_id,
            agent=Agent(ScriptedLLM(script), toolbox),
            stt=stt,
            tts=tts or FakeTTS(),
            engine=engine,
            send_json=send_json,
            transfer=transfer,
        )
        task = asyncio.create_task(session.run(inbox.get))
        await drive(stt)
        inbox.put_nowait({"event": "stop"})
        await asyncio.wait_for(task, 2)

    asyncio.run(go())
    return sent, transfers


def test_reply_is_spoken_and_latency_recorded(engine, toolbox):
    async def drive(stt):
        await asyncio.sleep(0.05)
        stt.queue.put_nowait(Transcript("when are you open", 0.99, True))
        await asyncio.sleep(0.1)

    sent, transfers = run_call(engine, toolbox, ["We open at nine."], drive)
    assert any(m["event"] == "media" for m in sent)
    assert transfers == []
    with Session(engine) as s:
        reply = s.exec(select(Turn)).all()[-1]
        assert s.exec(select(Call)).one().outcome == "info"
    assert reply.text == "We open at nine."
    assert reply.first_audio_ms is not None


def test_barge_in_clears_audio_and_marks_turn_interrupted(engine, toolbox):
    async def drive(stt):
        await asyncio.sleep(0.3)  # greeting finishes
        stt.queue.put_nowait(Transcript("tell me everything", 0.99, True))
        await asyncio.sleep(0.12)  # reply is mid-playback
        stt.queue.put_nowait(Transcript("stop stop", 0.9, False))
        await asyncio.sleep(0.1)

    sent, _ = run_call(
        engine, toolbox, ["A very long answer."], drive, tts=FakeTTS(chunk_delay=0.08)
    )
    assert any(m["event"] == "clear" for m in sent)
    with Session(engine) as s:
        assert s.exec(select(Turn)).all()[-1].interrupted


def test_asking_for_a_human_transfers_the_call(engine, toolbox):
    async def drive(stt):
        await asyncio.sleep(0.05)
        stt.queue.put_nowait(Transcript("get me a person", 0.99, True))
        await asyncio.sleep(0.2)

    script = [[("transfer_to_human", {"reason": "asked for a person"})]]
    _, transfers = run_call(engine, toolbox, script, drive)
    assert transfers == [""]
    with Session(engine) as s:
        assert s.exec(select(Call)).one().outcome == "transferred"


def test_tts_failure_hands_off(engine, toolbox):
    class BrokenTTS:
        async def synthesize(self, text):
            raise RuntimeError("down")
            yield b""

    async def drive(stt):
        await asyncio.sleep(0.1)

    _, transfers = run_call(engine, toolbox, [], drive, tts=BrokenTTS())
    assert transfers and "connect you" in transfers[0]
