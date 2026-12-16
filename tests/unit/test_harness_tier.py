"""단위: 티어 배관 — 긴급도 신호·세션 이력·사전·환경변수 이름 (P4-4, 설계 §8.1·§8.4, 부록 A)."""

from __future__ import annotations

from commandgrid.core.snapshot import build_snapshot
from commandgrid.core.world import ContactRecord, WorldState
from commandgrid.harness.tier import (
    DEFAULT_PRIOR_RATIO_MILLI,
    RoutingSpec,
    SeatTierState,
    tier_env_names,
    urgency_signals,
)
from commandgrid.scenarios import build_beachhead_scenario

SIDE = "BLUE"


def _world(*, severed: bool = False, interdiction: int = 0, contact: bool = True) -> WorldState:
    world = build_beachhead_scenario(seed=7)
    units = tuple(
        unit.model_copy(update={"comms": "SEVERED"}) if severed and unit.side == SIDE else unit
        for unit in world.units
    )
    supply = tuple(
        route.model_copy(
            update={
                "segments": tuple(
                    segment.model_copy(update={"interdiction": interdiction})
                    for segment in route.segments
                )
            }
        )
        if interdiction and route.side == SIDE
        else route
        for route in world.supply
    )
    contacts = world.contact_memory
    if contact:
        own = next(unit for unit in world.units if unit.side == SIDE and unit.strength > 0)
        enemy = next(unit for unit in world.units if unit.side != SIDE)
        contacts = (
            *contacts,
            ContactRecord(
                observer_side=SIDE,
                enemy_unit_id=enemy.unit_id,
                kind=enemy.kind,
                sector=own.sector,
                last_seen_tick=world.tick,
            ),
        )
    return world.model_copy(update={"units": units, "supply": supply, "contact_memory": contacts})


def _snapshot(world: WorldState):  # type: ignore[no-untyped-def]
    return build_snapshot(world, SIDE, "COMMANDER")


def test_urgency_signals_read_the_own_side_view() -> None:
    """통신 두절·보급로 손상·근접 접촉은 자기 진영 시야에서만 읽는다(§9.5)."""
    state = SeatTierState()
    signals = urgency_signals(_snapshot(_world(severed=True, interdiction=500)), state)
    assert signals.comms_severed is True
    assert signals.msr_degraded is True
    assert signals.contact_within_3 is True
    assert signals.contact_distance == 0


def test_quiet_world_has_no_urgency() -> None:
    """아무 일도 없으면 긴급도 0 — 평시는 `fast`다."""
    signals = urgency_signals(_snapshot(_world(contact=False)), SeatTierState())
    assert signals.comms_severed is False
    assert signals.msr_degraded is False
    assert signals.contact_distance > 3


def test_state_tracks_two_observations_and_timeout_streak() -> None:
    """`orders_last_2`는 무명령 판정의 근거이고, 타임아웃 연속은 성공에서 끊긴다(§8.1)."""
    state = SeatTierState()
    assert state.orders_last_2 == [1, 1]  # 경기 시작은 '무명령'이 아니다
    state.note(tier="fast", orders=0, timed_out=False)
    assert state.orders_last_2 == [1, 0]
    state.note(tier="deep", orders=0, timed_out=True)
    assert state.orders_last_2 == [0, 0]
    assert state.consecutive_timeouts == 1
    assert state.history == ("fast", "deep")
    state.note(tier=None, orders=0, timed_out=False)
    assert state.history == ("fast", "deep")  # 부르지 않은 관측은 티어 이력이 아니다
    assert state.calls_by_tier == {"fast": 1, "deep": 1}


def test_no_orders_last_two_fires_only_when_both_are_empty() -> None:
    state = SeatTierState()
    state.note(tier="fast", orders=0, timed_out=False)
    state.note(tier="fast", orders=0, timed_out=False)
    signals = urgency_signals(_snapshot(_world(contact=False)), state)
    assert signals.no_orders_last_2 is True


def test_tier_env_names_follow_appendix_a() -> None:
    """모델 이름은 코드가 아니라 환경변수 **이름**이 고른다(D-4, N-13)."""
    assert tier_env_names("BLUE", "fast", "MODEL") == "CG_BLUE_FAST_LLM_MODEL"
    assert tier_env_names("RED", "deep", "API_KEY") == "CG_RED_DEEP_LLM_API_KEY"


def test_prior_defaults_are_conservative() -> None:
    """사전 기본값은 fast 60%·deep 95% — 첫 경기는 대개 fast만 쓴다(§8.4)."""
    spec = RoutingSpec()
    assert DEFAULT_PRIOR_RATIO_MILLI == {"fast": 600, "deep": 950}
    assert spec.prior_for("fast", 2000) == 1200
    assert spec.prior_for("deep", 2000) == 1900
    assert RoutingSpec(prior_p95_ms={"deep": 900}).prior_for("deep", 2000) == 900


def test_unknown_tier_name_is_a_config_error() -> None:
    """티어 이름 오타는 조용히 무시되지 않는다 — 그 좌석은 라우팅이 사라진다."""
    import pytest

    from commandgrid.harness.tier import allowed_tier_specs

    with pytest.raises(ValueError, match="unknown tier"):
        allowed_tier_specs({"fast": None, "medium": None})  # type: ignore[dict-item]
