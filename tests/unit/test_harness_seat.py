"""단위: 좌석 — 진영당 1개(N-27), 좌석 스펙, 호출 수 계약, 레거시 대조군 (설계 §4.1·§4.9·§4.10)."""

from __future__ import annotations

from pathlib import Path
from typing import get_args

import pytest

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.orders import OrderKind
from commandgrid.harness.runner import MatchConfig
from commandgrid.harness.seat import (
    C2_CADENCE_TICKS,
    C2_DEADLINE_MS,
    C2_MAX_ORDERS,
    C2_ORDERS,
    C2_SEAT_NAME,
    C2_VALID_TICKS,
    CALL_HORIZONS,
    DEFAULT_SEAT_MODE,
    SEAT_MODES,
    c2_seat,
    legacy_seats,
    plan_seats,
    scheduled_calls,
    seats_for,
)
from commandgrid.scenarios import build_beachhead_scenario


def test_default_seat_mode_is_single_c2() -> None:
    """기본은 단일 C2 좌석이다 — 레거시 3좌석은 옵트인 대조군뿐(§4.7, N-27)."""
    assert DEFAULT_SEAT_MODE == "c2"
    assert SEAT_MODES == ("c2", "legacy")
    assert MatchConfig().seat_mode == "c2"
    seats = seats_for("BLUE")
    assert len(seats) == 1
    assert seats == (c2_seat("BLUE"),)


def test_c2_seat_contract_matches_design() -> None:
    seat = c2_seat("BLUE")
    assert seat.seat_id == f"BLUE:{C2_SEAT_NAME}" == "BLUE:TOC-C2"
    assert seat.role == "COMMANDER"  # 프로토콜 역할은 호환 유지
    assert seat.legacy is False
    assert seat.is_c2 is True
    assert seat.formation_id is None  # COP는 전구다
    # 11종 전부·상한 12·cadence 50(5초)·데드라인 2,000 ms = 유효 20틱
    assert seat.allowed_orders == C2_ORDERS
    assert len(seat.allowed_orders) == 11
    assert set(seat.allowed_orders) == set(get_args(OrderKind))
    assert seat.max_orders == C2_MAX_ORDERS == 12
    assert seat.cadence_ticks == C2_CADENCE_TICKS == 50
    assert seat.deadline_ms == C2_DEADLINE_MS == 2000
    assert seat.deadline_ticks == C2_VALID_TICKS == 20
    assert seat.valid_ticks == 20
    assert seat.effective_valid_ticks == 20
    assert seat.fallback is True  # 단일 좌석의 안전망(§4.11)


def test_c2_seat_counts_are_per_side() -> None:
    """호출 수는 cadence와 길이의 계약이다 — 27,000틱 540, 6,000틱 120(§4.9)."""
    seat = c2_seat("RED")
    assert seat.calls_within(27_000) == 540
    assert seat.calls_within(6_000) == 120
    assert seat.calls_within(0) == 0
    assert seat.calls_within(49) == 1
    assert seat.calls_within(50) == 1
    assert seat.calls_within(51) == 2
    # CALL_HORIZONS = (45분, 10분) — 두 지평에서 모두 계약 값과 맞는다.
    assert CALL_HORIZONS == (27_000, 6_000)
    assert [seat.calls_within(horizon) for horizon in CALL_HORIZONS] == [540, 120]
    assert scheduled_calls(27_000, 50) == 540
    assert scheduled_calls(6_000, 50) == 120
    with pytest.raises(ValueError):
        scheduled_calls(100, 0)


def test_c2_seat_due_ticks_are_every_fiftieth_tick() -> None:
    seat = c2_seat("BLUE")
    due = [tick for tick in range(150) if seat.due(tick)]
    assert due == [0, 50, 100]
    assert len(due) == seat.calls_within(150) == 3


def test_legacy_seats_keep_pre_p4_2_shape() -> None:
    """대조군은 P4-2 이전과 같은 cadence·역할 기본값이어야 비교가 성립한다."""
    seats = seats_for("BLUE", "legacy", formation_id="BLU-FMN-01")
    assert [seat.role for seat in seats] == ["COMMANDER", "BATTALION", "SORTIE"]
    assert [seat.seat_id for seat in seats] == [
        "BLUE:COMMANDER",
        "BLUE:BATTALION",
        "BLUE:SORTIE",
    ]
    assert [seat.cadence_ticks for seat in seats] == [150, 30, 50]
    assert all(seat.legacy for seat in seats)
    assert all(seat.fallback is False for seat in seats)
    # 스펙 필드가 None이면 역할 기본값(_role_orders·max_orders_for·DEFAULT_VALID_TICKS)이 걸린다.
    assert all(seat.allowed_orders is None for seat in seats)
    assert all(seat.max_orders is None for seat in seats)
    assert all(seat.valid_ticks is None for seat in seats)
    assert all(seat.deadline_ticks is None for seat in seats)
    assert seats[1].formation_id == "BLU-FMN-01"
    assert seats[1].effective_valid_ticks == 10
    assert seats[0].effective_valid_ticks == 150
    # 레거시 호출 수는 P4-2 이전 값 그대로(설계 §4.9 표): 1,620 / 360.
    assert sum(seat.calls_within(27_000) for seat in seats) == 1_620
    assert sum(seat.calls_within(6_000) for seat in seats) == 360
    assert seats == legacy_seats("BLUE", formation_id="BLU-FMN-01")


def test_unknown_seat_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="unknown seat mode"):
        seats_for("BLUE", "three")  # type: ignore[arg-type]


def test_plan_seats_covers_both_sides() -> None:
    plan = plan_seats()
    assert set(plan) == {"BLUE", "RED"}
    assert all(len(seats) == 1 for seats in plan.values())
    assert plan["RED"][0].seat_id == "RED:TOC-C2"
    legacy = plan_seats("legacy", formation_of={"BLUE": "BLU-FMN-01"})
    assert [seat.formation_id for seat in legacy["BLUE"]][1] == "BLU-FMN-01"
    assert legacy["RED"][1].formation_id is None


def test_c2_seat_snapshot_carries_the_override() -> None:
    """좌석 스펙은 P4-0의 오버라이드 경로(K-4)로만 세계에 닿는다 — 코어 변경 0."""
    world = build_beachhead_scenario(seed=7)
    snapshot = c2_seat("BLUE").snapshot(world)
    assert snapshot.role == "COMMANDER"
    assert snapshot.formation_id is None
    assert snapshot.allowed_orders == C2_ORDERS
    assert snapshot.max_orders == 12
    assert snapshot.valid_until_tick == world.tick + 20


def test_seat_to_slot_moves_the_contract() -> None:
    seat = c2_seat("BLUE")
    slot = seat.to_slot(RuleBotAdapter("BLUE"))
    assert slot.seat_id == "BLUE:TOC-C2"
    assert slot.seat_key == "BLUE:TOC-C2"
    assert slot.cadence_ticks == 50
    assert slot.deadline_ticks == 20  # 좌석 데드라인이 어댑터 자기보고보다 우선한다
    assert slot.fallback is True
    assert slot.allowed_orders == C2_ORDERS
    assert slot.max_orders == 12
    assert slot.valid_ticks == 20
    assert slot.formation_id is None


def test_match_config_reads_seat_mode_from_toml(tmp_path: Path) -> None:
    path = tmp_path / "match.toml"
    path.write_text(
        '[match]\nscenario = "sc-east-coast-01"\nseed = 7\nseat_mode = "legacy"\n',
        encoding="utf-8",
    )
    assert MatchConfig.from_toml(path).seat_mode == "legacy"
    path.write_text('[match]\nscenario = "sc-east-coast-01"\n', encoding="utf-8")
    assert MatchConfig.from_toml(path).seat_mode == "c2"


def test_seat_mode_rejects_unknown_value() -> None:
    with pytest.raises(ValueError):
        MatchConfig(seat_mode="three")  # type: ignore[arg-type]
