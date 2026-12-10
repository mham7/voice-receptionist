import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from tests.conftest import CONFIG
from voice import db
from voice.config import Settings
from voice.server import create_app
from voice.telephony import twilio


@pytest.fixture
def client(tmp_path):
    settings = Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        business_config=str(CONFIG),
        twilio_auth_token="test-token",
        public_url="https://example.test",
        dashboard_token="dash-token",
    )
    with TestClient(create_app(settings)) as c:
        yield c


def test_webhook_rejects_unsigned_requests(client):
    assert client.post("/twilio/voice", data={"CallSid": "CA1"}).status_code == 403


def test_webhook_returns_stream_twiml_when_signed(client):
    params = {"CallSid": "CA1", "From": "+447700900123"}
    signature = twilio.request_signature("test-token", "https://example.test/twilio/voice", params)
    response = client.post("/twilio/voice", data=params, headers={"X-Twilio-Signature": signature})
    assert response.status_code == 200
    assert 'url="wss://example.test/twilio/media"' in response.text


def test_media_socket_rejects_a_bad_token(client):
    with client.websocket_connect("/twilio/media") as ws:
        ws.send_json({"event": "start", "start": {"callSid": "CA1", "customParameters": {}}})
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
    assert closed.value.code == 1008


def test_stream_token_is_bound_to_the_call_and_expires():
    token = twilio.stream_token("s", "CA1", "+1")
    assert twilio.valid_stream_token("s", "CA1", "+1", token)
    assert not twilio.valid_stream_token("s", "CA2", "+1", token)
    assert not twilio.valid_stream_token("s", "CA1", "+1", twilio.stream_token("s", "CA1", "+1", 1))


def test_dashboard_api_requires_token(client):
    assert client.get("/api/calls").status_code == 401
    assert client.get("/api/calls", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_dashboard_api_returns_call_with_transcript(client):
    engine = client.app.state.engine
    call_id = db.start_call(engine, "CA9", "phone")
    db.add_turn(engine, call_id, "caller", "hello", confidence=0.9)
    auth = {"Authorization": "Bearer dash-token"}
    assert client.get("/api/calls", headers=auth).json()[0]["call_sid"] == "CA9"
    detail = client.get(f"/api/calls/{call_id}", headers=auth).json()
    assert detail["turns"][0]["text"] == "hello"
    assert client.get("/api/calls/999", headers=auth).status_code == 404
