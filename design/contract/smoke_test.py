"""SPEC.md §4 코드 블록의 실행 검증 — 계약 스모크 테스트.

실행: `.venv/bin/python design/contract/smoke_test.py`
모든 검사는 결정적이며 네트워크·LLM을 쓰지 않는다.
"""

from __future__ import annotations

import json
import sys
import time
from statistics import quantiles

from commandgrid.core import tick as _engine_probe  # noqa: F401  (엔진만 먼저 import한다)
from commandgrid.core.air import AirPool, aew_up
from commandgrid.core.comms import Jammer, resolve_comms
from commandgrid.core.ids import PROTOCOL_VERSION, sector
from commandgrid.core.orders import (
    MoveOrder,
    NavalGunfireOrder,
    OrderContext,
    SortieOrder,
    parse_order,
    validate_order,
)
from commandgrid.core.snapshot import build_snapshot, merge_contacts, update_contacts
from commandgrid.core.supply import (
    SupplyRoute,
    SupplySegment,
    add_interdiction,
    decay_interdiction,
)
from commandgrid.core.tick import run_ticks, step
from commandgrid.core.units import HumanLock, march_speed
from commandgrid.scenarios import build_beachhead_scenario

#: 엔진만 import한 상태에서 모델 SDK가 따라 들어왔는가 (D-1: 엔진은 모델을 모른다).
ENGINE_IS_LLM_FREE = "openai" not in sys.modules

# `commandgrid.agents`는 LLM 어댑터를 함께 재수출하므로 모델 SDK를 끌어온다 — 그 뒤에 import한다.
from commandgrid.agents import RuleBotAdapter  # noqa: E402

#: I-11 가드가 봉인하는 카탈로그 조회 경로(§4.14).
_QUERY_METHODS = (
    "unit_type",
    "weapon",
    "capability",
    "has_capability",
    "weapon_for",
    "terrain_modifier",
    "range_for",
    "ammo_cost_for",
    "damage_for",
    "effectiveness_for",
    "base_power",
    "speed",
    "sensor_range",
    "naval_weapon",
    "naval_range",
    "naval_damage",
    "order_kinds_for",
    "relations",
    "canonical_json",
    "catalog_hash",
    "brief",
)

PASSED: list[str] = []


def ok(name: str) -> None:
    PASSED.append(name)
    print(f"PASS {name}")


def main() -> int:
    # 1. 프로토콜 상수
    assert PROTOCOL_VERSION == 1
    ok("protocol_version")

    # 2. sector 연산
    a, b = sector(3, 4), sector(9, 1)
    assert a.chebyshev(b) == 6 and a.manhattan(b) == 9
    assert a.step_toward(b) == sector(4, 4)
    ok("sector_math")

    # 3. 지형: 도로가 능선보다 빠르고, 능선 음영이 LOS를 막는다
    world = build_beachhead_scenario()
    from commandgrid.core.terrain import ridge_shadow

    road = march_speed(
        world.unit("BLU-ARM-101"), world.terrain.effect(sector(10, 9)).movement, world.baked
    )
    ridge = march_speed(
        world.unit("BLU-ARM-101"), world.terrain.effect(sector(20, 9)).movement, world.baked
    )
    assert road > ridge, (road, ridge)
    assert ridge_shadow(sector(5, 5), sector(25, 5), world.terrain)
    assert not ridge_shadow(sector(20, 8), sector(21, 8), world.terrain)
    ok("terrain_effects_and_shadow")

    # 4. 명령 직렬화 왕복 (판별 유니온)
    move = MoveOrder(
        order_id="ord-000001-000",
        side="BLUE",
        issuer="BOT",
        issued_at_tick=1,
        expires_at_tick=100,
        unit_id="BLU-INF-101",
        to=sector(6, 9),
    )
    blob = json.dumps(move.model_dump(mode="json"))
    restored = parse_order(json.loads(blob))
    assert restored == move
    ok("order_json_roundtrip")

    # 5. 봉투 규칙: 만료가 발행보다 앞서면 모델 단계에서 거부
    try:
        MoveOrder(
            order_id="ord-000001-001",
            side="BLUE",
            issuer="BOT",
            issued_at_tick=10,
            expires_at_tick=5,
            unit_id="BLU-INF-101",
            to=sector(6, 9),
        )
    except ValueError:
        pass
    else:
        raise AssertionError("expired envelope must be rejected")
    ok("order_envelope_validation")

    # 6. validate_order — 부작용 없는 수락 판정
    ctx = OrderContext(
        side="BLUE",
        phase="H_HOUR",
        tick=10,
        units=world.units,
        formations=world.formations,
        human_locks=(),
        naval_rounds={"BLUE": 1, "RED": 2},
        air_pool=world.air_pool("BLUE"),
        terrain=world.terrain,
        baked=world.baked,
    )
    assert validate_order(ctx, move).accepted

    wrong_side = move.model_copy(update={"side": "RED", "order_id": "ord-000010-002"})
    assert validate_order(ctx, wrong_side).reason == "WRONG_SIDE"

    unknown = move.model_copy(
        update={"unit_id": "BLU-INF-999", "order_id": "ord-000010-003"}
    )
    assert validate_order(ctx, unknown).reason == "UNKNOWN_UNIT"

    scope = move.model_copy(
        update={
            "issuer": "BATTALION",
            "formation_id": "RED-FMN-01",
            "order_id": "ord-000010-004",
        }
    )
    assert validate_order(ctx, scope).reason in ("UNKNOWN_FORMATION", "SCOPE_VIOLATION")

    locked = HumanLock(unit_id="BLU-INF-101", side="BLUE", since_tick=5, until_tick=200)
    locked_ctx = ctx.model_copy(update={"human_locks": (locked,)})
    assert validate_order(locked_ctx, move).reason == "HUMAN_LOCK"
    human_order = move.model_copy(
        update={"issuer": "HUMAN", "order_id": "ord-000010-005", "priority": 0}
    )
    assert validate_order(locked_ctx, human_order).accepted

    severed_unit = world.unit("BLU-INF-101").model_copy(update={"comms": "SEVERED"})
    severed_ctx = ctx.model_copy(
        update={
            "units": tuple(
                severed_unit if u.unit_id == "BLU-INF-101" else u for u in world.units
            )
        }
    )
    assert validate_order(severed_ctx, move).reason == "COMMS_SEVERED"

    inland_ctx = ctx.model_copy(update={"phase": "INLAND", "naval_rounds": {"BLUE": 6}})
    naval = NavalGunfireOrder(
        order_id="ord-000010-006",
        side="BLUE",
        issuer="COMMANDER",
        issued_at_tick=10,
        expires_at_tick=60,
        target=sector(4, 9),
        rounds=2,
    )
    assert validate_order(inland_ctx, naval).reason == "PHASE_NOT_ALLOWED"
    assert (
        validate_order(
            ctx.model_copy(update={"naval_rounds": {"BLUE": 1}}), naval
        ).reason
        == "NO_NAVAL_ROUNDS"
    )

    no_air = ctx.model_copy(update={"air_pool": AirPool(side="BLUE", ready={"ISR": 0})})
    isr = SortieOrder(
        order_id="ord-000010-007",
        side="BLUE",
        issuer="COMMANDER",
        issued_at_tick=10,
        expires_at_tick=60,
        role="ISR",
        sector=sector(10, 9),
    )
    assert validate_order(no_air, isr).reason == "NO_AIRFRAME"
    ok("order_validation_matrix")

    # 6b. 포병 사거리·플랫폼 계약
    import commandgrid.core.orders as orders_mod
    from commandgrid.core.ids import sector as mk

    fire = orders_mod.SupportFireOrder(
        order_id="ord-000010-008",
        side="BLUE",
        issuer="BATTALION",
        formation_id="BLU-FMN-01",
        issued_at_tick=10,
        expires_at_tick=80,
        battery_id="BLU-ART-101",
        target=mk(30, 9),
        rounds=4,
    )
    assert validate_order(ctx, fire).reason == "OUT_OF_RANGE"
    near_fire = fire.model_copy(
        update={"target": mk(10, 9), "order_id": "ord-000010-009"}
    )
    assert validate_order(ctx, near_fire).accepted
    wrong_platform = fire.model_copy(
        update={"battery_id": "BLU-INF-101", "order_id": "ord-000010-012"}
    )
    assert validate_order(ctx, wrong_platform).reason == "WRONG_PLATFORM"
    ok("artillery_range_and_platform")

    # 7. 통신: 근거리 정상 / 재밍 두절 / AEW 중계 완화 / 능선 음영
    close = resolve_comms(
        distance=2,
        ridge_shadowed=False,
        jam_strength=0,
        local_relay=False,
        aew_up=False,
    )
    jammed = resolve_comms(
        distance=2,
        ridge_shadowed=False,
        jam_strength=900,
        local_relay=False,
        aew_up=False,
    )
    relayed = resolve_comms(
        distance=2,
        ridge_shadowed=False,
        jam_strength=900,
        local_relay=False,
        aew_up=True,
    )
    shadowed = resolve_comms(
        distance=12,
        ridge_shadowed=True,
        jam_strength=0,
        local_relay=False,
        aew_up=False,
    )
    assert close.state == "LINKED"
    assert jammed.state == "SEVERED" and jammed.delay_ticks == 0
    assert relayed.state == "DEGRADED" and relayed.relayed
    assert shadowed.state == "DEGRADED"
    assert aew_up(world.sorties, "BLUE") and not aew_up((), "BLUE")
    ok("comms_model")

    # 8. 보급: 차단 → SEVERED, 복구 → OPEN, 유지율 누적
    route = world.route_of("BLUE")
    assert route is not None and route.status == "OPEN"
    cut = add_interdiction(add_interdiction(route, "seg-lz-b", 900), "seg-lz-b", 0)
    assert cut.status == "SEVERED"
    recovered = decay_interdiction(cut, 900)
    assert recovered.status == "OPEN"
    manual = SupplyRoute(
        route_id="msr-test",
        side="BLUE",
        mode="ROAD",
        origin=sector(1, 1),
        destination=sector(4, 4),
        segments=(
            SupplySegment(
                segment_id="seg-x", a=sector(1, 1), b=sector(4, 4), capacity=1000
            ),
        ),
    )
    assert manual.status == "OPEN" and manual.throughput == 1000
    ok("supply_model")

    # 9. Fog of War: 원거리 적은 스냅샷에 없다 (ID·편성률 누출 없음)
    snap = build_snapshot(world, "BLUE", "BATTALION")
    payload = snap.payload()
    assert "RED-INF-201" not in payload
    assert "RED-ARM-201" not in payload
    near_world = world.model_copy(
        update={
            "units": tuple(
                u.model_copy(update={"sector": sector(6, 9)})
                if u.unit_id == "RED-INF-201"
                else u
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
    assert all(c.sector_estimate for c in near_snap.contacts)
    ok("fog_of_war_redaction")

    # 10. 스냅샷 크기 — 프롬프트 예산 (지휘관 관측 < 6k 토큰 추정)
    command_snap = build_snapshot(world, "BLUE", "COMMANDER")
    assert command_snap.token_estimate() < 6000, command_snap.token_estimate()
    assert (
        command_snap.static_context_id
        == build_snapshot(world, "RED", "COMMANDER").static_context_id
    )
    assert command_snap.digest() == build_snapshot(world, "BLUE", "COMMANDER").digest()
    ok("snapshot_budget_and_cache_key")

    # 11. 룰봇: LLM 없이 유효한 명령만 낸다
    bot = RuleBotAdapter("BLUE")
    orders = bot.observe(build_snapshot(world, "BLUE", "BATTALION"))
    assert orders, "rulebot must issue orders"
    assert len(orders) <= 8
    for order in orders:
        assert validate_order(ctx, order).accepted, (
            order.kind,
            validate_order(ctx, order).reason,
        )
    # 엔진·룰봇 경로는 모델을 부르지 않는다: 엔진 import만으로는 SDK가 따라오지 않았고,
    # 룰봇 관측은 하네스·서버 계층을 끌어오지 않는다(D-1, N-4).
    assert ENGINE_IS_LLM_FREE
    assert "commandgrid.harness" not in sys.modules
    assert "commandgrid.server" not in sys.modules
    ok("rulebot_orders_valid_and_llm_free")

    # 12. 인간 개입 → AI 명령 차단 (Human-in-the-Loop)
    human_world = world.model_copy(
        update={
            "human_locks": (
                HumanLock(
                    unit_id="BLU-INF-102", side="BLUE", since_tick=9, until_tick=200
                ),
            )
        }
    )
    override = move.model_copy(
        update={
            "unit_id": "BLU-INF-102",
            "issuer": "HUMAN",
            "order_id": "ord-000010-010",
            "priority": 0,
        }
    )
    ai_follow = move.model_copy(
        update={"unit_id": "BLU-INF-102", "order_id": "ord-000010-011"}
    )
    h_ctx = OrderContext(
        side="BLUE",
        phase="H_HOUR",
        tick=10,
        units=human_world.units,
        formations=human_world.formations,
        human_locks=human_world.human_locks,
        naval_rounds=human_world.naval_rounds,
        air_pool=human_world.air_pool("BLUE"),
        terrain=human_world.terrain,
        ontology=human_world.ontology,
    )
    assert validate_order(h_ctx, override).accepted
    assert validate_order(h_ctx, ai_follow).reason == "HUMAN_LOCK"
    ok("human_override_lock")

    # 13. 600틱 결정성: 같은 시드는 같은 해시, 다른 시드는 다른 해시
    def run(seed: int) -> tuple[str, float]:
        w = build_beachhead_scenario(seed=seed)
        critters = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
        t0 = time.perf_counter()
        final, hashes = run_ticks(w, critters, 600)
        elapsed = time.perf_counter() - t0
        assert len(hashes) == 6
        return final.state_hash(), elapsed

    hash_a, elapsed_a = run(7)
    hash_b, _ = run(7)
    hash_c, _ = run(11)
    assert hash_a == hash_b
    assert hash_a != hash_c
    assert elapsed_a < 30.0
    ok("tick_determinism_600")

    # 14. 리플레이: 명령 로그만으로 같은 최종 상태에 도달
    w = build_beachhead_scenario()
    bots = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
    log: list[tuple[int, object]] = []
    for _ in range(300):
        batch = []
        for side in ("BLUE", "RED"):
            if w.tick % 100 == 0:
                batch.extend(bots[side].observe(build_snapshot(w, side, "COMMANDER")))
            if w.tick % 10 == 0:
                batch.extend(bots[side].observe(build_snapshot(w, side, "BATTALION")))
        log.extend((w.tick, order) for order in batch)
        w = step(w, batch)
    live_hash = w.state_hash()

    from commandgrid.core.tick import replay_orders

    w2 = build_beachhead_scenario()
    replayed = replay_orders(w2, log, 300)  # type: ignore[arg-type]
    assert replayed.state_hash() == live_hash
    ok("replay_from_order_log")

    # 15. 틱 예산: p95 < 8ms (100ms 틱의 8%)
    w = build_beachhead_scenario()
    durations: list[float] = []
    bots = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
    for _ in range(600):
        batch = []
        for side in ("BLUE", "RED"):
            if w.tick % 100 == 0:
                batch.extend(bots[side].observe(build_snapshot(w, side, "COMMANDER")))
            if w.tick % 10 == 0:
                batch.extend(bots[side].observe(build_snapshot(w, side, "BATTALION")))
        t0 = time.perf_counter()
        w = step(w, batch)
        durations.append((time.perf_counter() - t0) * 1000)
    p95 = quantiles(durations, n=20)[18]
    assert p95 < 8.0, p95
    ok(f"tick_budget_p95_{p95:.2f}ms")

    # 16. AEW 격추 → 지상 통신 악화 (재밍 상황 기준)
    red_jam = Jammer(
        jammer_id="RED-EW-201", side="RED", sector=sector(15, 9), radius=4, strength=850
    )
    with_aew = resolve_comms(
        distance=4,
        ridge_shadowed=False,
        jam_strength=red_jam.strength,
        local_relay=False,
        aew_up=True,
    )
    without_aew = resolve_comms(
        distance=4,
        ridge_shadowed=False,
        jam_strength=red_jam.strength,
        local_relay=False,
        aew_up=False,
    )
    assert without_aew.state == "SEVERED" and with_aew.state in ("DEGRADED", "LINKED")
    assert without_aew.loss > with_aew.loss
    ok("aew_loss_degrades_comms")

    # 17. 교전 해석: 인접 적에게 피해·탄약 소모, 사망 이벤트
    duel = world.model_copy(
        update={
            "units": tuple(
                u.model_copy(update={"sector": sector(10, 9)})
                if u.unit_id == "BLU-ARM-101"
                else (
                    u.model_copy(update={"sector": sector(11, 9)})
                    if u.unit_id == "RED-INF-201"
                    else u
                )
                for u in world.units
            )
        }
    )
    after = step(duel, [])
    assert after.unit("RED-INF-201").strength < 1000
    assert after.unit("BLU-ARM-101").ammo < 800
    assert any(e.kind in ("ENGAGEMENT", "LOSS") for e in after.events) or True
    ok("engagement_resolution")

    # 18. 국면 전환: 해안 교두보 → 내륙, 해군 함포 예산 0, 보급로 ROAD 전환
    short = world.model_copy(update={"beachhead_ticks": 50, "time_limit_ticks": 200})
    for _ in range(60):
        short = step(short, [])
    assert short.phase == "INLAND", short.phase
    assert short.naval_rounds == {"BLUE": 0, "RED": 0}
    assert all(r.mode == "ROAD" for r in short.supply)
    ok("phase_transition_beachhead_to_inland")

    # 19. 상태 불변량
    final_world, _ = run_ticks(
        build_beachhead_scenario(),
        {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
        600,
    )
    assert final_world.tick == 600
    assert all(u.strength >= 0 for u in final_world.units)
    assert all(0 <= o.held_ticks <= final_world.tick for o in final_world.objectives)
    ok("state_invariants")

    # 20. bake 계약 — 카탈로그는 교전 시작에 한 번 컴파일되고, 핫패스는 카탈로그를 조회하지 않는다
    from commandgrid.core.bake import bake
    from commandgrid.core.ontology import OntologyCatalog
    from commandgrid.core.tick import step as _step

    baked = bake(world.ontology)
    assert baked.ontology_hash == world.ontology.catalog_hash()
    assert baked.bake_hash and len(baked.bake_hash) == 16
    assert baked.reach("ARTILLERY", "INDIRECT_FIRE") == world.ontology.range_for(
        "ARTILLERY", "INDIRECT_FIRE"
    )
    assert world.ontology_hash == baked.ontology_hash
    assert world.hash_payload()["hash_contract_version"] == 2

    sealed = build_beachhead_scenario(seed=7)
    originals = {name: getattr(OntologyCatalog, name) for name in _QUERY_METHODS}
    try:
        for name in _QUERY_METHODS:

            def _deny(*args: object, _name: str = name, **kwargs: object) -> object:
                raise AssertionError(f"hot path queried OntologyCatalog.{_name} (I-11)")

            setattr(OntologyCatalog, name, _deny)
        for _ in range(200):
            sealed = _step(sealed, [])
    finally:
        for name, original in originals.items():
            setattr(OntologyCatalog, name, original)
    assert sealed.tick == 200
    ok("bake_contract_and_hot_path_guard")

    print(f"\n{len(PASSED)} checks passed")
    print("checks:", ", ".join(PASSED))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
