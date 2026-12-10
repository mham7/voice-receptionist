import json

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from voice.models import Booking, BookingSlot, Message, ToolCall


def call(toolbox, tool, /, **args):
    return toolbox.execute(tool, json.dumps(args))


def book(toolbox, when="2027-03-02T10:00", service="haircut", phone="07700 900123"):
    return call(
        toolbox, "create_booking", name="Sam Reed", phone=phone, service=service, datetime=when
    )


def slots(toolbox, date="2027-03-02", service="haircut"):
    return call(toolbox, "check_availability", date=date, service=service)["available_times"]


def test_business_info_comes_from_config(toolbox):
    info = call(toolbox, "get_business_info")
    assert info["name"] == "Maple Street Barbers"
    assert info["hours"]["sun"] == "closed"


def test_open_day_lists_slots_within_hours(toolbox):
    times = slots(toolbox)
    assert times[0] == "09:00"
    assert times[-1] == "16:30"


def test_long_service_must_finish_before_closing(toolbox):
    assert slots(toolbox, service="cut-and-colour")[-1] == "15:30"


@pytest.mark.parametrize(
    "date",
    ["2027-03-07", "2027-12-25", "2027-02-26", "2028-01-10"],
    ids=["sunday", "closed-date", "past", "beyond-horizon"],
)
def test_no_slots(toolbox, date):
    assert slots(toolbox, date=date) == []


def test_today_excludes_times_already_passed(toolbox):
    assert slots(toolbox, date="2027-03-01")[0] == "09:30"


def test_booking_removes_the_slot(toolbox, engine):
    assert book(toolbox)["ok"]
    assert "10:00" not in slots(toolbox)
    with Session(engine) as s:
        booking = s.exec(select(Booking)).one()
    assert booking.phone == "07700900123"


def test_double_booking_rejected(toolbox):
    assert book(toolbox)["ok"]
    result = book(toolbox)
    assert not result["ok"]
    assert "not available" in result["error"]


def test_long_booking_blocks_every_slot_it_covers(toolbox):
    assert book(toolbox, service="cut-and-colour")["ok"]
    times = slots(toolbox)
    assert not {"10:00", "10:30", "11:00"} & set(times)
    assert "11:30" in times
    # 09:30 would run into the 10:00 appointment
    assert "09:00" not in slots(toolbox, service="cut-and-colour")


def test_capacity_allows_parallel_bookings(toolbox):
    toolbox.biz.capacity = 2
    assert book(toolbox)["ok"]
    assert book(toolbox)["ok"]
    assert not book(toolbox)["ok"]


def test_database_refuses_duplicate_slot(toolbox, engine):
    book(toolbox)
    with Session(engine) as s:
        existing = s.exec(select(BookingSlot)).one()
        duplicate = BookingSlot(
            slot_start=existing.slot_start, seat=existing.seat, booking_id=existing.booking_id
        )
    with pytest.raises(IntegrityError), Session(engine) as s:
        s.add(duplicate)
        s.commit()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"when": "2027-03-02T10:15"},
        {"when": "2027-03-02T20:00"},
        {"when": "2027-03-07T10:00"},
        {"when": "2027-02-26T10:00"},
        {"when": "tomorrow at ten"},
        {"when": "2027-03-02T10:00+00:00"},
        {"service": "massage"},
        {"phone": "call me"},
        {"phone": "123"},
    ],
)
def test_invalid_booking_rejected_and_nothing_saved(toolbox, engine, kwargs):
    result = book(toolbox, **kwargs)
    assert result["ok"] is False
    assert result["error"]
    with Session(engine) as s:
        assert s.exec(select(Booking)).all() == []


@pytest.mark.parametrize(
    "name,raw",
    [
        ("check_availability", "not json"),
        ("check_availability", '{"date": "2027-13-40", "service": "haircut"}'),
        ("check_availability", '{"date": "2027-03-02"}'),
        ("get_business_info", '{"surprise": 1}'),
        ("delete_everything", "{}"),
        ("transfer_to_human", '{"reason": ""}'),
    ],
)
def test_bad_arguments_return_errors_not_exceptions(toolbox, name, raw):
    assert toolbox.execute(name, raw)["ok"] is False


def test_take_message(toolbox, engine):
    result = call(
        toolbox, "take_message", name="Ana", phone="+44 7700 900999", message="Call me back"
    )
    assert result["ok"]
    with Session(engine) as s:
        assert s.exec(select(Message)).one().phone == "+447700900999"


def test_transfer_sets_reason(toolbox):
    assert call(toolbox, "transfer_to_human", reason="wants a person")["ok"]
    assert toolbox.transfer_reason == "wants a person"


def test_every_tool_call_is_persisted(toolbox, engine):
    call(toolbox, "get_business_info")
    book(toolbox, phone="x")
    with Session(engine) as s:
        rows = s.exec(select(ToolCall)).all()
    assert [(r.name, r.ok) for r in rows] == [
        ("get_business_info", True),
        ("create_booking", False),
    ]
