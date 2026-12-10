"""Run the scripted caller scenarios.

python -m evals.run             # against your real model (needs LLM_API_KEY)
python -m evals.run --offline   # scripted model: checks pipeline and guardrails only
"""

import argparse
import asyncio
import json
import logging
import sys
from datetime import datetime
from pathlib import Path

from sqlmodel import Session, col, select

from evals.scenarios import SCENARIOS, Scenario
from voice import db, scheduling
from voice.agent import Agent, Transfer
from voice.config import get_settings, load_business
from voice.llm import LLM, OpenAILLM, ScriptedLLM
from voice.models import Booking, Call, ToolCall
from voice.tools import ToolBox

NOW = datetime(2027, 3, 1, 9, 0)
ROOT = Path(__file__).resolve().parent.parent


async def run_scenario(scenario: Scenario, offline: bool) -> list[str]:
    """Return the list of failed checks (empty means pass)."""
    settings = get_settings()
    biz = load_business(ROOT / "config" / "business.yaml")
    engine = db.make_engine("sqlite://")
    for service_id, start in scenario.taken:
        service = biz.find_service(service_id)
        assert service
        scheduling.book(
            engine,
            biz,
            service,
            datetime.fromisoformat(start),
            NOW,
            name="Existing Customer",
            phone="07700900000",
            call_id=None,
        )

    call_id = db.start_call(engine, scenario.id, "eval")
    toolbox = ToolBox(engine, biz, call_id, now=lambda: NOW)
    scripted = ScriptedLLM(scenario.script)
    llm: LLM = scripted if offline else OpenAILLM(settings)
    agent = Agent(llm, toolbox, timeout_s=5 if offline else max(settings.llm_timeout_s, 20))

    transcript: list[str] = []
    for turn in scenario.turns:
        text, confidence = turn if isinstance(turn, tuple) else (turn, 1.0)
        db.add_turn(engine, call_id, "caller", text, confidence=confidence)
        transcript.append(f"caller: {text}")
        events = [e async for e in agent.respond(text, confidence)]
        transcript += [f"agent: {e}" for e in events]
        if any(isinstance(e, Transfer) for e in events):
            break
    db.end_call(engine, call_id, toolbox.transfer_reason)

    with Session(engine) as s:
        outcome = s.get_one(Call, call_id).outcome
        called = [t.name for t in s.exec(select(ToolCall).order_by(col(ToolCall.id))).all()]
        bookings = [
            (b.service_id, b.starts_at.isoformat(timespec="minutes"))
            for b in s.exec(select(Booking).where(Booking.call_id == call_id)).all()
        ]
    engine.dispose()

    failures = []
    if outcome not in scenario.outcomes:
        failures.append(f"outcome {outcome!r}, expected one of {scenario.outcomes}")
    failures += [f"did not call {t}" for t in scenario.must_call if t not in called]
    failures += [f"called forbidden {t}" for t in scenario.must_not_call if t in called]
    if bookings != scenario.bookings:
        failures.append(f"bookings {bookings}, expected {scenario.bookings}")
    if offline and scripted.steps:
        failures.append(f"{len(scripted.steps)} scripted steps never used")
    if failures:
        failures.append("tools called: " + (", ".join(called) or "none"))
        failures += transcript
    return failures


async def main_async(args: argparse.Namespace) -> int:
    settings = get_settings()
    if not args.offline and not settings.llm_api_key.get_secret_value():
        if "openai.com" in settings.llm_base_url:
            print("LLM_API_KEY is not set. Add it to .env, or run with --offline.")
            return 2
    chosen = [s for s in SCENARIOS if not args.only or s.id in args.only]
    if not chosen:
        print("No scenario matches.")
        return 2
    mode = "offline (scripted model)" if args.offline else f"model {settings.llm_model}"
    print(f"Running {len(chosen)} scenarios, {mode}\n")
    results = {}
    for scenario in chosen:
        failures = await run_scenario(scenario, args.offline)
        results[scenario.id] = failures
        print(f"{'FAIL' if failures else 'PASS'}  {scenario.id}")
        for line in failures:
            print(f"      {line}")
    passed = sum(not f for f in results.values())
    print(f"\n{passed}/{len(results)} passed")
    report = {"mode": mode, "passed": passed, "total": len(results), "failures": results}
    try:
        (ROOT / "evals" / "last_run.json").write_text(
            json.dumps(report, indent=2), encoding="utf-8"
        )
    except OSError as exc:  # e.g. read-only inside the container
        print(f"(report not saved: {exc.strerror})")
    return 0 if passed == len(results) else 1


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--only", nargs="+", help="scenario ids")
    logging.basicConfig(level=logging.ERROR)
    sys.exit(asyncio.run(main_async(parser.parse_args())))


if __name__ == "__main__":
    main()
