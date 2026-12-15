"""통합: 두 번째 시나리오(`sc-ridge-defense-01`)가 **같은 엔진**으로 완주한다.

이 파일이 증명하려는 것 (§2.7, §9.4 "새 시나리오는 엔진 변경 금지")

- 엔진에 시나리오 이름을 아는 코드가 없어도 두 번째 전장이 로드·완주·결정론을 만족한다.
- 두 시나리오는 **같은 온톨로지 카탈로그**를 공유한다 — 과적합 해소 1단계.
- 방향이 뒤집힌 전장(방어군 BLUE / 공격군 RED)에서도 룰봇 명령이 판정을 통과한다.
"""

from __future__ import annotations

from typing import Any

import pytest

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.orders import OrderContext, validate_order
from commandgrid.core.snapshot import build_snapshot
from commandgrid.core.tick import run_ticks
from commandgrid.scenarios import (
    build_beachhead_scenario,
    build_ridge_defense_scenario,
    build_ridge_terrain,
)

TICK_LIMIT = 27_000


def _bots() -> dict[str, RuleBotAdapter]:
    return {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}


def test_second_scenario_loads_without_engine_changes() -> None:
    world = build_ridge_defense_scenario(seed=7)
    assert world.scenario_id == "sc-ridge-defense-01"
    assert world.phase == "INLAND"  # 상륙 없음 — 함포 예산도 없다
    assert world.naval_rounds == {"BLUE": 0, "RED": 0}
    assert len(world.units_of("BLUE")) == 10
    assert len(world.units_of("RED")) == 10
    assert {o.objective_id for o in world.objectives} == {"OBJ-RG-01", "OBJ-RG-02"}
    assert world.supply and all(route.mode == "ROAD" for route in world.supply)
    # 해병은 상륙 시나리오 전용이다 — 두 번째 전장에는 없다.
    assert not any(unit.kind == "MARINE" for unit in world.units)


def test_both_scenarios_share_one_ontology_catalog() -> None:
    east = build_beachhead_scenario(seed=7)
    ridge = build_ridge_defense_scenario(seed=7)
    assert east.catalog_hash == ridge.catalog_hash
    assert east.ontology == ridge.ontology
    assert east.scenario_id != ridge.scenario_id


def test_second_scenario_terrain_has_two_ridges_and_a_pass() -> None:
    terrain = build_ridge_terrain()
    bands = [terrain.cell(_sector(x, 9)).band for x in range(32)]
    assert bands.count("RIDGE") >= 10
    # 협로(계곡)가 두 능선 사이에 있다 — 병목이 지형에서 나온다.
    assert terrain.cell(_sector(13, 9)).band == "VALLEY_ROAD"
    assert terrain.cell(_sector(20, 9)).band == "RIDGE"


def test_rulebot_orders_are_valid_in_the_second_scenario() -> None:
    world = build_ridge_defense_scenario(seed=7)
    ctx = OrderContext(
        side="BLUE",
        phase=world.phase,
        tick=world.tick,
        units=world.units,
        formations=world.formations,
        human_locks=world.human_locks,
        naval_rounds=world.naval_rounds,
        air_pool=world.air_pool("BLUE"),
        terrain=world.terrain,
        ontology=world.ontology,
    )
    orders = RuleBotAdapter("BLUE").observe(
        build_snapshot(world, "BLUE", "BATTALION", formation_id="BLU-FMN-01")
    )
    assert orders
    for order in orders:
        verdict = validate_order(ctx, order)
        assert verdict.accepted, (order.kind, verdict.reason)


@pytest.mark.slow
def test_second_scenario_completes_a_full_match() -> None:
    """룰봇끼리 완주한다 — 제한 시간(27,000틱) 안에 국면이 끝난다."""
    world, _ = run_ticks(build_ridge_defense_scenario(seed=7), _bots(), TICK_LIMIT)
    assert world.phase == "ENDED"
    assert world.tick <= TICK_LIMIT
    assert world.winner in ("BLUE", "RED", None)
    # 전투가 실제로 일어났다 — 아무도 죽지 않았다면 시나리오가 비어 있는 것이다.
    assert any(unit.strength < 1000 for unit in world.units)


def test_second_scenario_is_deterministic() -> None:
    def run(seed: int) -> str:
        world, _ = run_ticks(build_ridge_defense_scenario(seed=seed), _bots(), 600)
        return world.state_hash()

    assert run(7) == run(7)
    assert run(7) != run(11)


def _sector(x: int, y: int) -> Any:
    from commandgrid.core.ids import sector

    return sector(x, y)
