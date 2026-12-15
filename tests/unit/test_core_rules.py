"""core 규칙 단위 테스트 — SPEC §4 계약의 회귀 방어선."""

from __future__ import annotations

import json

import pytest

from commandgrid.core.air import AirPool, aew_up, burn_fuel
from commandgrid.core.balance import BalanceProfile, scale
from commandgrid.core.comms import Jammer, resolve_comms
from commandgrid.core.ids import PROTOCOL_VERSION, sector
from commandgrid.core.orders import (
    MoveOrder,
    NavalGunfireOrder,
    OrderContext,
    SortieOrder,
    SupportFireOrder,
    parse_order,
    validate_order,
)
from commandgrid.core.snapshot import build_snapshot, merge_contacts, update_contacts
from commandgrid.core.supply import SupplyRoute, SupplySegment, add_interdiction, decay_interdiction
from commandgrid.core.terrain import ridge_shadow
from commandgrid.core.units import HumanLock, march_speed, unit_power


def test_protocol_version_is_1() -> None:
    assert PROTOCOL_VERSION == 1


def test_sector_math_is_deterministic() -> None:
    a, b = sector(3, 4), sector(9, 1)
    assert a.chebyshev(b) == 6
    assert a.manhattan(b) == 9
    assert a.step_toward(b) == sector(4, 4)


def test_terrain_road_faster_than_ridge_and_shadow_blocks(world) -> None:
    armor = world.unit("BLU-ARM-101")
    road = march_speed(armor, world.terrain.effect(sector(10, 9)).movement, world.ontology)
    ridge = march_speed(armor, world.terrain.effect(sector(20, 9)).movement, world.ontology)
    assert road > ridge
    assert ridge_shadow(sector(5, 5), sector(25, 5), world.terrain)
    assert not ridge_shadow(sector(20, 8), sector(21, 8), world.terrain)


def test_order_json_roundtrip(world) -> None:
    move = MoveOrder(
        order_id="ord-000001-000",
        side="BLUE",
        issuer="BOT",
        issued_at_tick=1,
        expires_at_tick=100,
        unit_id="BLU-INF-101",
        to=sector(6, 9),
    )
    restored = parse_order(json.loads(json.dumps(move.model_dump(mode="json"))))
    assert restored == move


def test_order_envelope_rejects_expired() -> None:
    with pytest.raises(ValueError):
        MoveOrder(
            order_id="ord-000001-001",
            side="BLUE",
            issuer="BOT",
            issued_at_tick=10,
            expires_at_tick=5,
            unit_id="BLU-INF-101",
            to=sector(6, 9),
        )


def _ctx(world):
    return OrderContext(
        side="BLUE",
        phase="H_HOUR",
        tick=10,
        units=world.units,
        formations=world.formations,
        naval_rounds=world.naval_rounds,
        air_pool=world.air_pool("BLUE"),
        ontology=world.ontology,
    )


def test_order_validation_matrix(world) -> None:
    ctx = _ctx(world)
    move = MoveOrder(
        order_id="ord-000001-000",
        side="BLUE",
        issuer="BOT",
        issued_at_tick=1,
        expires_at_tick=100,
        unit_id="BLU-INF-101",
        to=sector(6, 9),
    )
    assert validate_order(ctx, move).accepted
    wrong_side = move.model_copy(update={"side": "RED", "order_id": "ord-000010-002"})
    assert validate_order(ctx, wrong_side).reason == "WRONG_SIDE"
    unknown = move.model_copy(update={"unit_id": "BLU-INF-999", "order_id": "ord-000010-003"})
    assert validate_order(ctx, unknown).reason == "UNKNOWN_UNIT"

    locked = HumanLock(unit_id="BLU-INF-101", side="BLUE", since_tick=5, until_tick=200)
    locked_ctx = ctx.model_copy(update={"human_locks": (locked,)})
    assert validate_order(locked_ctx, move).reason == "HUMAN_LOCK"
    human = move.model_copy(update={"issuer": "HUMAN", "order_id": "ord-000010-005", "priority": 0})
    assert validate_order(locked_ctx, human).accepted


def test_artillery_range_and_platform(world) -> None:
    ctx = _ctx(world)
    fire = SupportFireOrder(
        order_id="ord-000010-008",
        side="BLUE",
        issuer="BATTALION",
        formation_id="BLU-FMN-01",
        issued_at_tick=10,
        expires_at_tick=80,
        battery_id="BLU-ART-101",
        target=sector(30, 9),
        rounds=4,
    )
    assert validate_order(ctx, fire).reason == "OUT_OF_RANGE"
    near = fire.model_copy(update={"target": sector(10, 9), "order_id": "ord-000010-009"})
    assert validate_order(ctx, near).accepted
    wrong = fire.model_copy(update={"battery_id": "BLU-INF-101", "order_id": "ord-000010-012"})
    assert validate_order(ctx, wrong).reason == "WRONG_PLATFORM"


def test_naval_gunfire_needs_phase_and_rounds(world) -> None:
    ctx = _ctx(world)
    naval = NavalGunfireOrder(
        order_id="ord-000010-006",
        side="BLUE",
        issuer="COMMANDER",
        issued_at_tick=10,
        expires_at_tick=60,
        target=sector(4, 9),
        rounds=3,
    )
    assert validate_order(ctx.model_copy(update={"naval_rounds": {"BLUE": 1}}), naval).reason == (
        "NO_NAVAL_ROUNDS"
    )
    inland = ctx.model_copy(update={"phase": "INLAND", "naval_rounds": {"BLUE": 6}})
    assert validate_order(inland, naval).reason == "PHASE_NOT_ALLOWED"


def test_sortie_needs_airframe(world) -> None:
    ctx = _ctx(world)
    isr = SortieOrder(
        order_id="ord-000010-007",
        side="BLUE",
        issuer="COMMANDER",
        issued_at_tick=10,
        expires_at_tick=60,
        role="ISR",
        sector=sector(10, 9),
    )
    no_air = ctx.model_copy(update={"air_pool": AirPool(side="BLUE", ready={"ISR": 0})})
    assert validate_order(no_air, isr).reason == "NO_AIRFRAME"


def test_comms_states_and_aew_relay() -> None:
    close = resolve_comms(
        distance=2, ridge_shadowed=False, jam_strength=0, local_relay=False, aew_up=False
    )
    jammed = resolve_comms(
        distance=2, ridge_shadowed=False, jam_strength=900, local_relay=False, aew_up=False
    )
    relayed = resolve_comms(
        distance=2, ridge_shadowed=False, jam_strength=900, local_relay=False, aew_up=True
    )
    assert close.state == "LINKED"
    assert jammed.state == "SEVERED" and jammed.delay_ticks == 0
    assert relayed.state == "DEGRADED" and relayed.relayed


def test_jammer_affects_radius() -> None:
    jam = Jammer(jammer_id="RED-EW-201", side="RED", sector=sector(15, 9), radius=3, strength=850)
    assert jam.affects(sector(16, 9))
    assert not jam.affects(sector(25, 9))


def test_supply_interdiction_roundtrip(world) -> None:
    route = world.route_of("BLUE")
    assert route is not None and route.status == "OPEN"
    cut = add_interdiction(route, "seg-lz-b", 900)
    assert cut.status == "SEVERED"
    recovered = decay_interdiction(cut, 900)
    assert recovered.status == "OPEN"


def test_fuel_burn_triggers_rtb() -> None:
    from commandgrid.core.air import Sortie

    sortie = Sortie(
        sortie_id="BLU-AIR-001", side="BLUE", role="ISR", sector=sector(10, 9), fuel=251
    )
    after = burn_fuel(sortie)
    assert after.fuel == 250 and after.state == "RTB"
    assert aew_up((), "BLUE") is False


def test_unit_power_integer_math(world) -> None:
    armor = world.unit("BLU-ARM-101")
    power = unit_power(armor, world.ontology)
    expected = 1000 * 1000 * (500 + armor.morale // 2) * 1000 // 1_000_000_000
    assert power == expected


def test_scale_is_floor_division() -> None:
    assert scale(850, 500) == 425
    assert scale(999, 1000) == 999
    assert scale(1, 0) == 0


def test_balance_profile_fingerprint_changes_with_values() -> None:
    a = BalanceProfile()
    b = a.model_copy(update={"damage_divisor": 400})
    assert a.name != b.name


def test_fog_of_war_redacts_enemy_ids(world) -> None:
    snap = build_snapshot(world, "BLUE", "BATTALION")
    payload = snap.payload()
    assert "RED-INF-201" not in payload
    assert "RED-ARM-201" not in payload
    near_world = world.model_copy(
        update={
            "units": tuple(
                u.model_copy(update={"sector": sector(6, 9)}) if u.unit_id == "RED-INF-201" else u
                for u in world.units
            )
        }
    )
    seen = merge_contacts((), update_contacts(near_world), 0)
    assert any(r.enemy_unit_id == "RED-INF-201" for r in seen)
    near_snap = build_snapshot(
        near_world.model_copy(update={"contact_memory": seen}), "BLUE", "BATTALION"
    )
    assert any(c.kind_guess == "INFANTRY" for c in near_snap.contacts)
    assert not any(hasattr(c, "strength") for c in near_snap.contacts)


def test_snapshot_budget_and_cache_key(world) -> None:
    snap = build_snapshot(world, "BLUE", "COMMANDER")
    assert snap.token_estimate() < 6000
    assert snap.static_context_id == build_snapshot(world, "RED", "COMMANDER").static_context_id
    assert snap.digest() == build_snapshot(world, "BLUE", "COMMANDER").digest()


def test_scenario_carries_tuned_balance(world) -> None:
    from commandgrid.core.balance import TUNED

    assert world.balance == TUNED
    assert world.balance.assault_side == "BLUE"


def test_supply_route_model() -> None:
    route = SupplyRoute(
        route_id="msr-test",
        side="BLUE",
        mode="ROAD",
        origin=sector(1, 1),
        destination=sector(4, 4),
        segments=(
            SupplySegment(segment_id="seg-x", a=sector(1, 1), b=sector(4, 4), capacity=1000),
        ),
    )
    assert route.status == "OPEN" and route.throughput == 1000
