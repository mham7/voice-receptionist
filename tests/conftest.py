from datetime import datetime
from pathlib import Path

import pytest

from voice import db
from voice.config import load_business
from voice.tools import ToolBox

NOW = datetime(2027, 3, 1, 9, 0)  # a Monday
CONFIG = Path(__file__).resolve().parent.parent / "config" / "business.yaml"


@pytest.fixture
def biz():
    return load_business(CONFIG)


@pytest.fixture
def engine():
    e = db.make_engine("sqlite://")
    yield e
    e.dispose()


@pytest.fixture
def toolbox(engine, biz):
    return ToolBox(engine, biz, db.start_call(engine, "test", "eval"), now=lambda: NOW)
