"""The five tools the model can call. Every argument is validated here, never trusted."""

import json
import logging
import re
import time
from collections.abc import Callable
from datetime import date, datetime
from typing import Annotated, Any
from zoneinfo import ZoneInfo

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import Engine
from sqlmodel import Session

from voice import scheduling
from voice.config import BusinessConfig, Service
from voice.models import Message, ToolCall

log = logging.getLogger(__name__)


def _phone(value: str) -> str:
    cleaned = re.sub(r"[\s\-().]", "", value)
    if not re.fullmatch(r"\+?\d{7,15}", cleaned):
        raise ValueError("not a valid phone number; ask the caller to repeat it")
    return cleaned


Phone = Annotated[str, AfterValidator(_phone)]
Name = Annotated[str, Field(min_length=2, max_length=80)]


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoArgs(Args):
    pass


class AvailabilityArgs(Args):
    date: date
    service: str = Field(description="Service id or name")


class BookingArgs(Args):
    name: Name
    phone: Phone
    service: str = Field(description="Service id or name")
    datetime: Annotated[
        str, Field(description="Local start time, ISO 8601 without timezone: 2027-03-02T10:30")
    ]


class MessageArgs(Args):
    name: Name
    phone: Phone
    message: str = Field(min_length=1, max_length=1000)


class TransferArgs(Args):
    reason: str = Field(min_length=1, max_length=200)


TOOLS: dict[str, tuple[type[Args], str]] = {
    "get_business_info": (NoArgs, "Hours, address, services, prices and FAQs."),
    "check_availability": (AvailabilityArgs, "Free appointment times for a service on a date."),
    "create_booking": (
        BookingArgs,
        "Book an appointment. Only after the caller has confirmed name, phone, service and time.",
    ),
    "take_message": (MessageArgs, "Save a message for the team to call back."),
    "transfer_to_human": (TransferArgs, "Hand the call to a person."),
}


def tool_specs() -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": description,
                "parameters": model.model_json_schema(),
            },
        }
        for name, (model, description) in TOOLS.items()
    ]


class ToolBox:
    """Tools bound to one call."""

    def __init__(
        self,
        engine: Engine,
        biz: BusinessConfig,
        call_id: int,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.engine = engine
        self.biz = biz
        self.call_id = call_id
        self.now = now or (lambda: datetime.now(ZoneInfo(biz.timezone)).replace(tzinfo=None))
        self.transfer_reason = ""

    def execute(self, name: str, raw_arguments: str) -> dict[str, Any]:
        started = time.monotonic()
        result = self._run(name, raw_arguments)
        with Session(self.engine) as s:
            s.add(
                ToolCall(
                    call_id=self.call_id,
                    name=name,
                    arguments=raw_arguments,
                    result=json.dumps(result),
                    ok=result["ok"],
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
            )
            s.commit()
        return result

    def _run(self, name: str, raw_arguments: str) -> dict[str, Any]:
        if name not in TOOLS:
            return _error(f"Unknown tool {name}.")
        try:
            args = TOOLS[name][0].model_validate_json(raw_arguments or "{}")
            handler = getattr(self, f"_{name}")
            return {"ok": True, **handler(args)}
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors()
            )
            return _error(f"Invalid arguments. {problems}")
        except scheduling.BookingError as exc:
            return _error(str(exc))
        except Exception:
            log.exception("tool failed", extra={"tool": name, "call_id": self.call_id})
            return _error("The system could not do that. Offer to take a message.")

    def _service(self, value: str) -> Service:
        service = self.biz.find_service(value)
        if service is None:
            names = ", ".join(s.name for s in self.biz.services)
            raise scheduling.BookingError(f"We don't offer that. Services: {names}.")
        return service

    def _get_business_info(self, _: NoArgs) -> dict[str, Any]:
        b = self.biz
        return {
            "name": b.name,
            "address": b.address,
            "hours": {
                day: f"{span[0]:%H:%M}-{span[1]:%H:%M}" if span else "closed"
                for day, span in b.hours.items()
            },
            "closed_dates": [d.isoformat() for d in b.closed_dates if d >= self.now().date()],
            "services": [s.model_dump() for s in b.services],
            "faqs": [f.model_dump() for f in b.faqs],
        }

    def _check_availability(self, args: AvailabilityArgs) -> dict[str, Any]:
        service = self._service(args.service)
        slots = scheduling.available_slots(self.engine, self.biz, service, args.date, self.now())
        return {
            "date": args.date.isoformat(),
            "weekday": f"{args.date:%A}",
            "service": service.name,
            "available_times": [f"{s:%H:%M}" for s in slots],
        }

    def _create_booking(self, args: BookingArgs) -> dict[str, Any]:
        service = self._service(args.service)
        try:
            start = datetime.fromisoformat(args.datetime)
        except ValueError:
            raise scheduling.BookingError("datetime must look like 2027-03-02T10:30.") from None
        if start.tzinfo is not None:
            raise scheduling.BookingError("datetime must be local time without a timezone.")
        booking = scheduling.book(
            self.engine,
            self.biz,
            service,
            start,
            self.now(),
            name=args.name,
            phone=args.phone,
            call_id=self.call_id,
        )
        return {
            "booking_id": booking.id,
            "service": service.name,
            "starts_at": booking.starts_at.isoformat(timespec="minutes"),
        }

    def _take_message(self, args: MessageArgs) -> dict[str, Any]:
        with Session(self.engine) as s:
            s.add(Message(call_id=self.call_id, **args.model_dump()))
            s.commit()
        return {"saved": True}

    def _transfer_to_human(self, args: TransferArgs) -> dict[str, Any]:
        self.transfer_reason = args.reason
        return {"transferring": True}


def _error(message: str) -> dict[str, Any]:
    return {"ok": False, "error": message}
