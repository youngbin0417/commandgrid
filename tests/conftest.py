"""공통 픽스처: 봇 페어와 기준 시나리오."""

from __future__ import annotations

import pytest

from commandgrid.agents import RuleBotAdapter
from commandgrid.scenarios import build_beachhead_scenario


def bots() -> dict[str, RuleBotAdapter]:
    return {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}


@pytest.fixture
def world():
    return build_beachhead_scenario(seed=7)
