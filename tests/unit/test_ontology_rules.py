"""온톨로지가 **엔진 규칙**을 실제로 움직이는지 — 능력 판정·MSR 복구·사거리.

온톨로지가 문서 장식이 아니라 판정의 출처임을 보이는 테스트다. 여기서 고정하는 것:

- 명령 판정은 병종 이름이 아니라 능력을 본다(`WRONG_PLATFORM`).
- 관측자 자격(`SPOTTER`)도 능력이다 — 포병·보급 부대는 함포 관측자가 될 수 없다.
- 공병 `MSR_REPAIR`는 보급로 근처에서만, 통신이 살아 있을 때만 차단 피해 회복을 앞당긴다.
- 직접사격 능력이 없는 병종은 인접한 적을 쏘지 않는다.
"""

from __future__ import annotations

from typing import Any

from commandgrid.core.ids import sector
from commandgrid.core.orders import (
    JamOrder,
    NavalGunfireOrder,
    OrderContext,
    SupportFireOrder,
    validate_order,
)
from commandgrid.core.supply import SupplyRoute, SupplySegment, add_interdiction, decay_interdiction
from commandgrid.core.tick import repair_bonus, step


def _ctx(world: Any, **updates: Any) -> OrderContext:
    return OrderContext(
        side="BLUE",
        phase=world.phase,
        tick=world.tick,
        units=updates.get("units", world.units),
        formations=world.formations,
        human_locks=world.human_locks,
        naval_rounds=world.naval_rounds,
        air_pool=world.air_pool("BLUE"),
        terrain=world.terrain,
        ontology=world.ontology,
    )


def _support_fire(battery_id: str, target: Any) -> SupportFireOrder:
    return SupportFireOrder(
        order_id="ord-000010-300",
        side="BLUE",
        issuer="BATTALION",
        formation_id="BLU-FMN-01",
        issued_at_tick=10,
        expires_at_tick=200,
        battery_id=battery_id,
        target=target,
        rounds=4,
    )


def _jam(unit_id: str, target: Any) -> JamOrder:
    return JamOrder(
        order_id="ord-000010-301",
        side="BLUE",
        issuer="BATTALION",
        formation_id="BLU-FMN-01",
        issued_at_tick=10,
        expires_at_tick=200,
        unit_id=unit_id,
        target=target,
        duration_ticks=200,
    )


# --- 능력 기반 플랫폼 판정 -----------------------------------------------------


def test_support_fire_requires_indirect_fire_capability(world: Any) -> None:
    ctx = _ctx(world)
    assert ctx.baked is not None and ctx.baked.has("ARTILLERY", "INDIRECT_FIRE")
    assert validate_order(ctx, _support_fire("BLU-ART-101", sector(10, 9))).accepted
    # 보급·보병은 간접화력 능력이 없다 — 병종 이름 비교가 아니라 능력 판정이다.
    for unit_id in ("BLU-SUP-101", "BLU-INF-101"):
        verdict = validate_order(ctx, _support_fire(unit_id, sector(6, 9)))
        assert verdict.reason == "WRONG_PLATFORM", unit_id


def test_jam_requires_jamming_capability(world: Any) -> None:
    ctx = _ctx(world)
    assert validate_order(ctx, _jam("BLU-EW-101", sector(7, 11))).accepted
    verdict = validate_order(ctx, _jam("BLU-ARM-101", sector(7, 9)))
    assert verdict.reason == "WRONG_PLATFORM"


def test_spotter_must_have_the_spotter_capability(world: Any) -> None:
    ctx = _ctx(world)
    order = NavalGunfireOrder(
        order_id="ord-000010-302",
        side="BLUE",
        issuer="COMMANDER",
        issued_at_tick=10,
        expires_at_tick=200,
        target=sector(4, 9),
        rounds=1,
        spotter_id="BLU-ART-101",  # 포병은 관측자 자격이 없다
    )
    verdict = validate_order(ctx, order)
    assert verdict.reason == "NO_OBSERVER"
    assert verdict.retryable is True
    assert "SPOTTER" in verdict.detail
    ok = order.model_copy(update={"spotter_id": "BLU-REC-101"})
    assert validate_order(ctx, ok).accepted


# --- 직접사격 능력 -------------------------------------------------------------


def test_unit_without_direct_fire_does_not_shoot(world: Any) -> None:
    """보급 부대는 인접한 적을 쏘지 않는다 — 카탈로그가 사거리 0을 준다."""
    moved = tuple(
        unit.model_copy(update={"sector": sector(20, 2)})
        if unit.unit_id == "BLU-SUP-101"
        else (
            unit.model_copy(update={"sector": sector(21, 2)})
            if unit.unit_id == "RED-INF-201"
            else unit
        )
        for unit in world.units
    )
    after = step(world.model_copy(update={"units": moved}), [])
    assert after.unit("RED-INF-201").strength == 1000
    assert after.unit("BLU-SUP-101").rounds_fired == 0


# --- MSR_REPAIR ---------------------------------------------------------------


def _cut_route(world: Any, amount: int = 600) -> SupplyRoute:
    route = world.route_of("BLUE")
    assert route is not None
    return add_interdiction(route, "seg-lz-b", amount)


def test_engineer_near_the_msr_accelerates_repair(world: Any) -> None:
    cut = _cut_route(world)
    units = {unit.unit_id: unit for unit in world.units}
    bonus = repair_bonus(world.baked, world.terrain, units, cut)
    assert bonus == world.ontology.msr_repair.bonus_per_tick
    assert decay_interdiction(cut, 1 + bonus).throughput > decay_interdiction(cut, 1).throughput


def test_no_repair_bonus_without_an_engineer_that_can_reach(world: Any) -> None:
    cut = _cut_route(world)
    units = {unit.unit_id: unit for unit in world.units}
    far = units["BLU-ENG-101"].model_copy(update={"sector": sector(20, 9)})
    assert repair_bonus(world.baked, world.terrain, {**units, "BLU-ENG-101": far}, cut) == 0
    silent = units["BLU-ENG-101"].model_copy(update={"comms": "SEVERED"})
    assert repair_bonus(world.baked, world.terrain, {**units, "BLU-ENG-101": silent}, cut) == 0
    dead = units["BLU-ENG-101"].model_copy(update={"strength": 0})
    assert repair_bonus(world.baked, world.terrain, {**units, "BLU-ENG-101": dead}, cut) == 0
    # 다른 진영 공병은 우리 보급로를 고치지 않는다.
    enemy = units["BLU-ENG-101"].model_copy(update={"side": "RED"})
    assert repair_bonus(world.baked, world.terrain, {**units, "BLU-ENG-101": enemy}, cut) == 0


def test_repair_bonus_is_weaker_on_a_ridge(world: Any) -> None:
    """능선대 보급로에서는 복구 효율이 60%다 — 지형 보정이 실제 값에 반영된다."""
    ridge_route = SupplyRoute(
        route_id="msr-test-ridge",
        side="BLUE",
        mode="ROAD",
        origin=sector(18, 10),
        destination=sector(20, 10),
        segments=(
            SupplySegment(segment_id="seg-r1", a=sector(19, 10), b=sector(20, 10), capacity=900),
        ),
    )
    cut = add_interdiction(ridge_route, "seg-r1", 600)
    engineer = world.unit("BLU-ENG-101").model_copy(update={"sector": sector(19, 11)})
    units = {unit.unit_id: unit for unit in world.units}
    units[engineer.unit_id] = engineer
    assert world.terrain.cell(engineer.sector).band == "RIDGE"
    bonus = repair_bonus(world.baked, world.terrain, units, cut)
    assert bonus == world.ontology.msr_repair.bonus_per_tick * 600 // 1000
    assert bonus < world.ontology.msr_repair.bonus_per_tick


def test_zero_interdiction_makes_repair_a_no_op(world: Any) -> None:
    """시나리오에서 차단이 없으면 MSR_REPAIR는 상태를 바꾸지 않는다(기존 동작 보존)."""
    route = world.route_of("BLUE")
    assert route is not None and route.segments[0].interdiction == 0
    units = {unit.unit_id: unit for unit in world.units}
    bonus = repair_bonus(world.baked, world.terrain, units, route)
    assert decay_interdiction(route, 1 + bonus) == decay_interdiction(route, 1)
