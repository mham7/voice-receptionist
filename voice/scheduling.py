"""Availability and booking rules. This is the only source of truth for free slots."""

import math
from datetime import date, datetime, timedelta

from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from voice.config import WEEKDAYS, BusinessConfig, Service
from voice.models import Booking, BookingSlot


class BookingError(Exception):
    """A booking request that breaks a business rule. The message is safe to read to the model."""


def _units(biz: BusinessConfig, service: Service, start: datetime) -> list[datetime]:
    count = math.ceil(service.duration_minutes / biz.slot_minutes)
    return [start + timedelta(minutes=biz.slot_minutes * i) for i in range(count)]


def _candidate_starts(biz: BusinessConfig, service: Service, day: date) -> list[datetime]:
    span = biz.hours.get(WEEKDAYS[day.weekday()])  # type: ignore[call-overload]
    if span is None or day in biz.closed_dates:
        return []
    start, close = datetime.combine(day, span[0]), datetime.combine(day, span[1])
    out = []
    while start + timedelta(minutes=service.duration_minutes) <= close:
        out.append(start)
        start += timedelta(minutes=biz.slot_minutes)
    return out


def _taken_seats(session: Session, units: list[datetime]) -> dict[datetime, set[int]]:
    rows = session.exec(select(BookingSlot).where(col(BookingSlot.slot_start).in_(units))).all()
    taken: dict[datetime, set[int]] = {}
    for row in rows:
        taken.setdefault(row.slot_start, set()).add(row.seat)
    return taken


def available_slots(
    engine: Engine, biz: BusinessConfig, service: Service, day: date, now: datetime
) -> list[datetime]:
    if day > now.date() + timedelta(days=biz.booking_horizon_days):
        return []
    starts = [s for s in _candidate_starts(biz, service, day) if s > now]
    if not starts:
        return []
    all_units = sorted({u for s in starts for u in _units(biz, service, s)})
    with Session(engine) as session:
        taken = _taken_seats(session, all_units)
    return [
        s
        for s in starts
        if all(len(taken.get(u, ())) < biz.capacity for u in _units(biz, service, s))
    ]


def book(
    engine: Engine,
    biz: BusinessConfig,
    service: Service,
    start: datetime,
    now: datetime,
    *,
    name: str,
    phone: str,
    call_id: int | None,
) -> Booking:
    if start <= now:
        raise BookingError("That time is in the past.")
    if start not in available_slots(engine, biz, service, start.date(), now):
        raise BookingError("That time is not available. Call check_availability and offer a slot.")
    units = _units(biz, service, start)
    with Session(engine, expire_on_commit=False) as session:
        taken = _taken_seats(session, units)
        booking = Booking(
            call_id=call_id,
            name=name,
            phone=phone,
            service_id=service.id,
            starts_at=start,
            ends_at=start + timedelta(minutes=service.duration_minutes),
        )
        session.add(booking)
        session.flush()
        assert booking.id is not None
        for unit in units:
            free = set(range(biz.capacity)) - taken.get(unit, set())
            if not free:
                raise BookingError("That time was just taken.")
            session.add(BookingSlot(slot_start=unit, seat=min(free), booking_id=booking.id))
        try:
            session.commit()
        except IntegrityError as exc:
            raise BookingError("That time was just taken.") from exc
        return booking
