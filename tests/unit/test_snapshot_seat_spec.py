"""좌석 스펙 오버라이드 경로 (K-4) — 기본값은 오늘 그대로, 좌석 스펙은 덮어쓸 수 있다.

P4-0은 **경로만** 만든다. 그래서 두 가지를 함께 고정한다.

- 기본 매치(역할 기본값)의 관측이 바뀌지 않았다: 허용 명령·상한·유효기간이 예전 값 그대로.
- 좌석 스펙이 주어지면 허용 명령(최대 11종)·`max_orders`(≤12)·`valid_until_tick`을 덮어쓴다.
  단일 C2 좌석(P4-2)은 이 경로로 11종·12개를 건다.

상한은 스키마가 강제한다 — 두 개를 함께 넘기면 매치가 아니라 검증에서 막힌다.
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.snapshot import build_snapshot
from commandgrid.harness.runner import AgentSpec
from commandgrid.harness.scheduler import AgentSlot
from commandgrid.scenarios import build_beachhead_scenario

ALL_ORDERS: tuple[str, ...] = (
    "move",
    "attack",
    "defend",
    "support_fire",
    "resupply",
    "recon",
    "jam",
    "withdraw",
    "hold",
    "sortie",
    "naval_gunfire",
)


@pytest.fixture
def world() -> Any:
    return build_beachhead_scenario(seed=7)


# --- 기본값 불변 ---------------------------------------------------------------


def test_role_defaults_are_unchanged(world: Any) -> None:
    """P4-0은 기본 동작을 바꾸지 않는다 — 역할 계약 그대로다."""
    commander = build_snapshot(world, "BLUE", "COMMANDER")
    assert commander.allowed_orders == (
        "sortie",
        "naval_gunfire",
        "attack",
        "defend",
        "support_fire",
    )
    assert commander.max_orders == 3
    assert commander.valid_until_tick == world.tick + 150

    battalion = build_snapshot(world, "BLUE", "BATTALION", formation_id="BLU-FMN-01")
    assert battalion.allowed_orders == (
        "move",
        "attack",
        "defend",
        "support_fire",
        "resupply",
        "recon",
        "jam",
        "withdraw",
        "hold",
    )
    assert battalion.max_orders == 8
    assert battalion.valid_until_tick == world.tick + 10

    sortie = build_snapshot(world, "BLUE", "SORTIE")
    assert sortie.allowed_orders == ("sortie",)
    assert sortie.max_orders == 2


# --- 오버라이드 ---------------------------------------------------------------


def test_seat_spec_overrides_all_three_fields(world: Any) -> None:
    snapshot = build_snapshot(
        world,
        "BLUE",
        "COMMANDER",
        allowed_orders=ALL_ORDERS,
        max_orders=12,
        valid_ticks=20,
    )
    assert snapshot.allowed_orders == ALL_ORDERS
    assert snapshot.max_orders == 12
    assert snapshot.valid_until_tick == world.tick + 20
    # 관측 payload에도 그대로 실린다 — 어댑터가 읽는 계약이다.
    assert '"max_orders":12' in snapshot.payload()
    assert '"valid_until_tick":20' in snapshot.payload()


def test_override_does_not_change_the_world_or_the_identity(world: Any) -> None:
    """오버라이드는 관측의 계약일 뿐 세계 상태가 아니다 — 해시가 흔들리지 않는다."""
    before = world.state_hash()
    build_snapshot(world, "BLUE", "COMMANDER", allowed_orders=ALL_ORDERS, max_orders=12)
    assert world.state_hash() == before
    assert world.tick == 0


def test_more_than_eleven_order_kinds_is_refused(world: Any) -> None:
    with pytest.raises(ValidationError):
        build_snapshot(world, "BLUE", "COMMANDER", allowed_orders=(*ALL_ORDERS, "hold"))


def test_more_than_twelve_orders_is_refused(world: Any) -> None:
    with pytest.raises(ValidationError):
        build_snapshot(world, "BLUE", "COMMANDER", max_orders=13)


# --- 설정 → 좌석 → 관측 -------------------------------------------------------


def test_agent_spec_carries_the_seat_override_to_the_slot(world: Any) -> None:
    spec = AgentSpec(
        adapter="rulebot",
        allowed_orders=ALL_ORDERS,
        max_orders=12,
        valid_ticks=20,
    )
    slot = AgentSlot.for_agent(
        RuleBotAdapter("BLUE"),
        "BLUE",
        "COMMANDER",
        cadence_ticks=50,
        allowed_orders=spec.allowed_orders,
        max_orders=spec.max_orders,
        valid_ticks=spec.valid_ticks,
    )
    snapshot = slot.snapshot(world)
    assert snapshot.allowed_orders == ALL_ORDERS
    assert snapshot.max_orders == 12
    assert snapshot.valid_until_tick == 20


def test_agent_spec_rejects_out_of_contract_values() -> None:
    with pytest.raises(ValidationError):
        AgentSpec(max_orders=13)
    with pytest.raises(ValidationError):
        AgentSpec(allowed_orders=(*ALL_ORDERS, "hold"))


def test_default_agent_spec_keeps_role_defaults(world: Any) -> None:
    """설정을 비우면 좌석 스펙은 None이고, 관측은 역할 기본값을 쓴다(기본 매치 불변)."""
    slot = AgentSlot.for_agent(RuleBotAdapter("BLUE"), "BLUE", "BATTALION", cadence_ticks=30)
    assert slot.allowed_orders is None and slot.max_orders is None and slot.valid_ticks is None
    snapshot = slot.snapshot(world)
    assert snapshot.max_orders == 8
    assert snapshot.valid_until_tick == world.tick + 10
