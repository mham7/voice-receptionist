import base64
import hashlib
import hmac
import time
from xml.sax.saxutils import escape, quoteattr

import httpx

from voice.config import Settings

STREAM_TOKEN_TTL_S = 300


def request_signature(auth_token: str, url: str, params: dict[str, str]) -> str:
    """Twilio's X-Twilio-Signature: HMAC-SHA1 over the URL plus sorted form fields."""
    payload = url + "".join(k + params[k] for k in sorted(params))
    digest = hmac.new(auth_token.encode(), payload.encode(), hashlib.sha1).digest()
    return base64.b64encode(digest).decode()


def stream_token(secret: str, call_sid: str, caller: str, now: float | None = None) -> str:
    """Short-lived proof that a media WebSocket came from our own TwiML."""
    expires = int(now or time.time()) + STREAM_TOKEN_TTL_S
    return f"{expires}.{_mac(secret, call_sid, caller, expires)}"


def valid_stream_token(secret: str, call_sid: str, caller: str, token: str) -> bool:
    expires, _, mac = token.partition(".")
    if not secret or not expires.isdigit() or int(expires) < time.time():
        return False
    return hmac.compare_digest(mac.encode(), _mac(secret, call_sid, caller, int(expires)).encode())


def _mac(secret: str, call_sid: str, caller: str, expires: int) -> str:
    message = f"{call_sid}|{caller}|{expires}".encode()
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def connect_twiml(ws_url: str, parameters: dict[str, str]) -> str:
    params = "".join(
        f"<Parameter name={quoteattr(k)} value={quoteattr(v)}/>" for k, v in parameters.items()
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f"<Response><Connect><Stream url={quoteattr(ws_url)}>{params}</Stream></Connect></Response>"
    )


def dial_twiml(number: str, say: str = "") -> str:
    spoken = f"<Say>{escape(say)}</Say>" if say else ""
    return f"<Response>{spoken}<Dial>{escape(number)}</Dial></Response>"


async def transfer_call(settings: Settings, call_sid: str, twiml: str) -> None:
    """Replace the live call's instructions, which ends the media stream and dials out."""
    sid = settings.twilio_account_sid
    url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls/{call_sid}.json"
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(
            url,
            data={"Twiml": twiml},
            auth=(sid, settings.twilio_auth_token.get_secret_value()),
        )
        response.raise_for_status()
