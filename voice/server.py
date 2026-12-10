"""FastAPI app: Twilio webhook, media WebSocket, dashboard API and static dashboard."""

import asyncio
import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles

from voice import api, db
from voice.agent import Agent
from voice.config import Settings, get_settings, load_business
from voice.llm import OpenAILLM
from voice.speech.factory import make_stt, make_tts
from voice.telephony import twilio
from voice.telephony.session import CallSession
from voice.tools import ToolBox

log = logging.getLogger(__name__)
DASHBOARD_DIR = Path(__file__).resolve().parent.parent / "dashboard" / "dist"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.business = load_business(settings.business_config)
        app.state.engine = db.make_engine(settings.database_url)
        yield
        app.state.engine.dispose()

    app = FastAPI(title="voice-receptionist", lifespan=lifespan)
    app.state.settings = settings
    app.include_router(api.router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/twilio/voice")
    async def incoming_call(request: Request) -> Response:
        secret = settings.twilio_auth_token.get_secret_value()
        if not secret or not settings.public_url:
            raise HTTPException(503, "Set TWILIO_AUTH_TOKEN and PUBLIC_URL.")
        params = dict(parse_qsl((await request.body()).decode(), keep_blank_values=True))
        base = settings.public_url.rstrip("/")
        # Sign against the public URL: behind a tunnel, request.url is the internal one.
        url = base + request.url.path
        if request.url.query:
            url += "?" + request.url.query
        expected = twilio.request_signature(secret, url, params)
        given = request.headers.get("x-twilio-signature", "")
        if not hmac.compare_digest(given.encode(), expected.encode()):
            raise HTTPException(403, "Bad Twilio signature.")
        call_sid, caller = params.get("CallSid", ""), params.get("From", "")
        ws_url = "ws" + base.removeprefix("http") + "/twilio/media"
        twiml = twilio.connect_twiml(
            ws_url,
            {"token": twilio.stream_token(secret, call_sid, caller), "from": caller},
        )
        return Response(twiml, media_type="application/xml")

    @app.websocket("/twilio/media")
    async def media(ws: WebSocket) -> None:
        await ws.accept()
        try:
            start = await asyncio.wait_for(_wait_for_start(ws), 10)
        except (TimeoutError, WebSocketDisconnect, ValueError):
            await _close(ws, 1008)
            return
        call_sid = start.get("callSid", "")
        custom = start.get("customParameters", {})
        caller = custom.get("from", "")
        secret = settings.twilio_auth_token.get_secret_value()
        if not twilio.valid_stream_token(secret, call_sid, caller, custom.get("token", "")):
            await _close(ws, 1008)
            return

        engine, biz = app.state.engine, app.state.business

        async def transfer(say: str) -> None:
            await twilio.transfer_call(
                settings, call_sid, twilio.dial_twiml(biz.handoff_phone, say)
            )

        call_id = db.start_call(engine, call_sid, "phone", caller)
        try:
            agent = Agent(
                OpenAILLM(settings),
                ToolBox(engine, biz, call_id),
                timeout_s=settings.llm_timeout_s,
                min_confidence=settings.stt_min_confidence,
                max_low_confidence=settings.max_low_confidence,
            )
            session = CallSession(
                stream_sid=start["streamSid"],
                call_id=call_id,
                agent=agent,
                stt=make_stt(settings),
                tts=make_tts(settings),
                engine=engine,
                send_json=ws.send_json,
                transfer=transfer,
            )
        except Exception:
            # Misconfiguration must not leave the caller in silence.
            log.exception("could not start call session")
            db.end_call(engine, call_id, "agent failed to start")
            await transfer("Sorry, let me connect you to someone.")
            await _close(ws, 1011)
            return
        try:
            await session.run(ws.receive_json)
        except WebSocketDisconnect:
            pass
        await _close(ws, 1000)

    if DASHBOARD_DIR.is_dir():
        app.mount("/", StaticFiles(directory=DASHBOARD_DIR, html=True), name="dashboard")
    return app


async def _wait_for_start(ws: WebSocket) -> dict:
    while True:
        message = await ws.receive_json()
        if message.get("event") == "start":
            return message["start"]


async def _close(ws: WebSocket, code: int) -> None:
    try:
        await ws.close(code)
    except (RuntimeError, WebSocketDisconnect):
        pass


app = create_app()
