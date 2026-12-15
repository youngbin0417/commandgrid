"""통합: 룰봇 매치 완주·휴먼 개입 잠금·국면 전환·틱 예산."""

from __future__ import annotations

import time
from statistics import quantiles

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.ids import sector
from commandgrid.core.orders import MoveOrder, OrderContext, validate_order
from commandgrid.core.snapshot import build_snapshot
from commandgrid.core.tick import replay_orders, run_ticks, step
from commandgrid.core.units import HumanLock
from commandgrid.scenarios import build_beachhead_scenario


def _batch(world, bots):
    batch = []
    for side in ("BLUE", "RED"):
        if world.tick % 100 == 0:
            batch.extend(bots[side].observe(build_snapshot(world, side, "COMMANDER")))
        if world.tick % 10 == 0:
            batch.extend(bots[side].observe(build_snapshot(world, side, "BATTALION")))
    return batch


def test_rulebot_orders_are_valid(world) -> None:
    bots = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
    ctx = OrderContext(
        side="BLUE",
        phase="H_HOUR",
        tick=0,
        units=world.units,
        formations=world.formations,
        naval_rounds=world.naval_rounds,
        air_pool=world.air_pool("BLUE"),
        ontology=world.ontology,
    )
    orders = bots["BLUE"].observe(build_snapshot(world, "BLUE", "BATTALION"))
    assert orders and len(orders) <= 8
    for order in orders:
        verdict = validate_order(ctx, order)
        assert verdict.accepted, (order.kind, verdict.reason)


def test_rulebot_match_completes_within_limit() -> None:
    world, hashes = run_ticks(
        build_beachhead_scenario(seed=7),
        {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
        27_000,
    )
    assert world.phase == "ENDED"
    assert world.winner is not None
    assert len(hashes) >= 40


def test_tuned_match_ends_without_one_sided_sweep() -> None:
    """P1-8 게이트 회귀: 같은 시나리오에서 양쪽 승리가 모두 가능해야 한다."""
    outcomes: list[str | None] = []
    for seed in (7, 8):
        world, _ = run_ticks(
            build_beachhead_scenario(seed=seed),
            {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
            27_000,
        )
        outcomes.append(world.winner)
    assert outcomes[0] != outcomes[1], f"one-sided across seeds: {outcomes}"


def test_replay_from_order_log(world) -> None:
    bots = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
    log: list[tuple[int, object]] = []
    for _ in range(300):
        batch = _batch(world, bots)
        log.extend((world.tick, order) for order in batch)
        world = step(world, batch)
    live_hash = world.state_hash()
    replayed = replay_orders(build_beachhead_scenario(), log, 300)  # type: ignore[arg-type]
    assert replayed.state_hash() == live_hash


def test_tick_budget_p95_under_8ms(world) -> None:
    bots = {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}
    durations: list[float] = []
    for _ in range(600):
        batch = _batch(world, bots)
        t0 = time.perf_counter()
        world = step(world, batch)
        durations.append((time.perf_counter() - t0) * 1000)
    p95 = quantiles(durations, n=20)[18]
    assert p95 < 8.0, p95


def test_human_lock_blocks_ai_but_not_human(world) -> None:
    locked_world = world.model_copy(
        update={
            "human_locks": (
                HumanLock(unit_id="BLU-INF-102", side="BLUE", since_tick=0, until_tick=200),
            )
        }
    )
    ctx = OrderContext(
        side="BLUE",
        phase="H_HOUR",
        tick=10,
        units=locked_world.units,
        formations=locked_world.formations,
        human_locks=locked_world.human_locks,
        naval_rounds=locked_world.naval_rounds,
        air_pool=locked_world.air_pool("BLUE"),
        ontology=locked_world.ontology,
    )
    override = MoveOrder(
        order_id="ord-000010-010",
        side="BLUE",
        issuer="HUMAN",
        issued_at_tick=10,
        expires_at_tick=100,
        priority=0,
        unit_id="BLU-INF-102",
        to=sector(5, 9),
    )
    ai_follow = override.model_copy(
        update={"issuer": "BOT", "order_id": "ord-000010-011", "priority": 1}
    )
    assert validate_order(ctx, override).accepted
    assert validate_order(ctx, ai_follow).reason == "HUMAN_LOCK"


def test_phase_transition_and_hold_victory_fields(world) -> None:
    short = world.model_copy(update={"beachhead_ticks": 50, "time_limit_ticks": 200})
    for _ in range(60):
        short = step(short, [])
    assert short.phase == "INLAND"
    assert short.naval_rounds == {"BLUE": 0, "RED": 0}
    assert all(r.mode == "ROAD" for r in short.supply)
    assert all(not obj.hold_victory for obj in short.objectives)


def test_state_invariants_after_run() -> None:
    final, _ = run_ticks(
        build_beachhead_scenario(),
        {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
        600,
    )
    assert final.tick == 600
    assert all(u.strength >= 0 for u in final.units)
    assert all(0 <= o.held_ticks <= final.tick for o in final.objectives)
