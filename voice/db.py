from typing import Any

from sqlalchemy import Engine
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from voice.models import Booking, Call, Message, Turn, utcnow


def make_engine(url: str) -> Engine:
    kwargs: dict[str, Any] = {}
    if url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    engine = create_engine(url, pool_pre_ping=True, **kwargs)
    # ponytail: create_all, no migrations. Add Alembic before the first schema change on real data.
    SQLModel.metadata.create_all(engine)
    return engine


def start_call(engine: Engine, call_sid: str, channel: str, caller_phone: str = "") -> int:
    with Session(engine) as s:
        call = Call(call_sid=call_sid, channel=channel, caller_phone=caller_phone)
        s.add(call)
        s.commit()
        assert call.id is not None
        return call.id


def add_turn(engine: Engine, call_id: int, role: str, text: str, **metrics: Any) -> None:
    with Session(engine) as s:
        s.add(Turn(call_id=call_id, role=role, text=text, **metrics))
        s.commit()


def end_call(engine: Engine, call_id: int, transfer_reason: str = "") -> str:
    """Close the call and derive its outcome from what was actually persisted."""
    with Session(engine) as s:
        call = s.get_one(Call, call_id)
        if transfer_reason:
            outcome = "transferred"
        elif s.exec(select(Booking).where(Booking.call_id == call_id)).first():
            outcome = "booked"
        elif s.exec(select(Message).where(Message.call_id == call_id)).first():
            outcome = "message_taken"
        elif s.exec(select(Turn).where(Turn.call_id == call_id, Turn.role == "caller")).first():
            outcome = "info"
        else:
            outcome = "abandoned"
        call.outcome = outcome
        call.transfer_reason = transfer_reason
        call.ended_at = utcnow()
        s.add(call)
        s.commit()
        return outcome
