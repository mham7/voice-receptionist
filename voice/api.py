"""Read-only API for the dashboard. Protected by a bearer token."""

import hmac
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlmodel import Session, col, select

from voice.models import Booking, Call, Message, ToolCall, Turn


def require_token(request: Request) -> None:
    expected = request.app.state.settings.dashboard_token.get_secret_value()
    if not expected:
        raise HTTPException(503, "Set DASHBOARD_TOKEN to enable the dashboard API.")
    given = request.headers.get("authorization", "").removeprefix("Bearer ")
    if not hmac.compare_digest(given.encode(), expected.encode()):
        raise HTTPException(401, "Invalid dashboard token.")


def get_session(request: Request) -> Iterator[Session]:
    with Session(request.app.state.engine) as session:
        yield session


router = APIRouter(prefix="/api", dependencies=[Depends(require_token)])


@router.get("/calls")
def list_calls(
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    session: Session = Depends(get_session),  # noqa: B008
) -> list[Call]:
    query = select(Call).order_by(col(Call.id).desc()).offset(offset).limit(limit)
    return list(session.exec(query).all())


@router.get("/calls/{call_id}")
def call_detail(
    call_id: int,
    session: Session = Depends(get_session),  # noqa: B008
) -> dict[str, Any]:
    call = session.get(Call, call_id)
    if call is None:
        raise HTTPException(404, "Call not found.")

    def related(model: Any) -> list[Any]:
        query = select(model).where(model.call_id == call_id).order_by(model.id)
        return list(session.exec(query).all())

    return {
        "call": call,
        "turns": related(Turn),
        "tool_calls": related(ToolCall),
        "bookings": related(Booking),
        "messages": related(Message),
    }
