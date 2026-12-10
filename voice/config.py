from datetime import date, time
from functools import lru_cache
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo

import yaml
from pydantic import BaseModel, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
Weekday = Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


class Service(BaseModel):
    id: str
    name: str
    duration_minutes: int = Field(gt=0)
    price: str = ""


class FAQ(BaseModel):
    q: str
    a: str


class BusinessConfig(BaseModel):
    name: str
    timezone: str
    address: str = ""
    greeting: str
    tone: str
    handoff_phone: str = Field(pattern=r"^\+\d{7,15}$")
    hours: dict[Weekday, tuple[time, time] | None]
    closed_dates: list[date] = []
    slot_minutes: int = Field(default=30, gt=0)
    capacity: int = Field(default=1, gt=0)
    booking_horizon_days: int = Field(default=60, gt=0)
    services: list[Service] = Field(min_length=1)
    faqs: list[FAQ] = []

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        ZoneInfo(v)
        return v

    @field_validator("hours")
    @classmethod
    def _open_before_close(cls, v: dict) -> dict:
        for day, span in v.items():
            if span and span[0] >= span[1]:
                raise ValueError(f"{day}: opening time must be before closing time")
        return v

    def find_service(self, value: str) -> Service | None:
        wanted = value.strip().lower()
        return next((s for s in self.services if wanted in (s.id.lower(), s.name.lower())), None)


def load_business(path: str | Path) -> BusinessConfig:
    return BusinessConfig.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./receptionist.db"
    business_config: str = "config/business.yaml"

    llm_base_url: str = "https://api.openai.com/v1"
    llm_api_key: SecretStr = SecretStr("")
    llm_model: str = "gpt-4o-mini"
    llm_timeout_s: float = 6.0

    stt_provider: str = "deepgram"
    tts_provider: str = "elevenlabs"
    deepgram_api_key: SecretStr = SecretStr("")
    deepgram_model: str = "nova-3"
    elevenlabs_api_key: SecretStr = SecretStr("")
    elevenlabs_voice_id: str = "JBFqnCBsd6RMkjVDRZzb"
    elevenlabs_model: str = "eleven_flash_v2_5"
    openai_api_key: SecretStr = SecretStr("")
    openai_tts_model: str = "tts-1"
    openai_tts_voice: str = "alloy"

    stt_min_confidence: float = 0.55
    max_low_confidence: int = 2

    twilio_account_sid: str = ""
    twilio_auth_token: SecretStr = SecretStr("")
    public_url: str = ""
    dashboard_token: SecretStr = SecretStr("")


@lru_cache
def get_settings() -> Settings:
    return Settings()
