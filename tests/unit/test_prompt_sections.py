"""두 시나리오·여러 틱에서 실제 조립한 프롬프트가 2,200 아래인가 (SPEC §10 P4-3 완료 조건).

여기서 재는 것은 **어댑터가 정말 보내는 바이트**다. 어댑터의 `prompt_sections()`로 섹션을 꺼내고,
하네스의 `assemble()`이 그 섹션과 `snapshot.payload()`를 예산에 맞춰 조립한다. 어댑터가 따로
조립하는 경로가 없으므로 "잰 것"과 "보낸 것"이 같다.

`[T0]` — 실모델 호출 없이 결정론적으로 잰다. 접촉·사건이 많은 중반 틱(500·1,500·3,000)을 포함한다.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest

from commandgrid.agents.llm import LLMSettings, OpenAICompatibleAdapter, join_sections
from commandgrid.agents.rulebot import RuleBotAdapter
from commandgrid.core.ids import Side
from commandgrid.core.orders import Order
from commandgrid.core.snapshot import FogOfWarSnapshot, estimate_tokens
from commandgrid.core.tick import step
from commandgrid.core.world import WorldState
from commandgrid.harness.prompt_budget import (
    PROMPT_CAP_TOKENS,
    SECTION_CAPS,
    PromptPlan,
    assemble,
    estimate_sections,
)
from commandgrid.harness.seat import c2_seat
from commandgrid.scenarios import build_beachhead_scenario, build_ridge_defense_scenario

SCENARIOS = {
    "sc-east-coast-01": build_beachhead_scenario,
    "sc-ridge-defense-01": build_ridge_defense_scenario,
}
#: 시나리오 시작 · 접촉이 붙는 초반 · 교전이 몰리는 중반 · 후반.
SAMPLE_TICKS: tuple[int, ...] = (0, 500, 1_500, 3_000)
SIDES: tuple[Side, ...] = ("BLUE", "RED")


def _adapter(side: Side, snapshot: FogOfWarSnapshot) -> OpenAICompatibleAdapter:
    """정적 prefix만 쓰는 어댑터 — 네트워크를 타지 않는다(호출은 하지 않는다)."""
    return OpenAICompatibleAdapter(
        LLMSettings(model="stub-model", scenario_brief=""),
        side=side,
        role=snapshot.role,
        api_key="test-key",
    )


def plan_for(snapshot: FogOfWarSnapshot) -> PromptPlan:
    adapter = _adapter(snapshot.side, snapshot)
    return assemble(
        sections=adapter.prompt_sections(snapshot),
        payload=snapshot.payload(),
        build_prefix=lambda drop: adapter.static_prefix(snapshot, drop=drop),
    )


def _advance(world: WorldState, ticks: int) -> WorldState:
    """룰봇 양 진영으로 틱을 전진시킨다(엔진 경로 그대로 — 스냅샷만 뽑는다)."""
    bots = {side: RuleBotAdapter(side) for side in SIDES}
    while world.tick < ticks and world.phase != "ENDED":
        orders: list[Order] = []
        for side, bot in bots.items():
            orders.extend(bot.observe(c2_seat(side).snapshot(world)))
        world = step(world, orders)
    return world


@pytest.mark.slow
@pytest.mark.parametrize(("scenario_id", "builder"), sorted(SCENARIOS.items()))
def test_prompt_stays_under_the_hard_cap_across_the_match(
    scenario_id: str, builder: Callable[..., WorldState]
) -> None:
    world = builder(seed=7)
    seen: list[tuple[str, int, int]] = []
    for tick in SAMPLE_TICKS:
        world = _advance(world, tick)
        for side in SIDES:
            snapshot = c2_seat(side).snapshot(world)
            plan = plan_for(snapshot)
            seen.append((side, snapshot.tick, plan.budget.estimated_tokens))

            assert plan.budget.estimated_tokens <= PROMPT_CAP_TOKENS, (
                f"{scenario_id} {side} tick={snapshot.tick} 프롬프트가 상한을 넘었다"
            )
            # 상한 아래면 자르지 않는다 — 접촉·사건을 공짜로 버리지 않는다(§7.3 L2는 최후).
            assert plan.budget.trims == ()
            assert plan.skipped is False
            # prefix는 어댑터가 실제로 보낼 바이트와 같다.
            assert plan.prefix == join_sections(adapter_sections(snapshot))
    assert len(seen) == len(SAMPLE_TICKS) * len(SIDES)
    # 표본이 전부 시작 틱은 아니다 — 중반 틱이 실제로 재졌는지 확인한다(조용한 no-op 방지).
    assert max(tick for _, tick, _ in seen) >= 1_500


@pytest.mark.slow
@pytest.mark.parametrize(("scenario_id", "builder"), sorted(SCENARIOS.items()))
def test_fixed_sections_hold_their_own_caps(
    scenario_id: str, builder: Callable[..., WorldState]
) -> None:
    """고정 섹션은 제 상한 안에 있다 — 넘으면 payload가 아니라 **생성기**를 고쳐야 한다(§7.1)."""
    world = builder(seed=7)
    snapshot = c2_seat("BLUE").snapshot(world)
    sections = adapter_sections(snapshot)

    measured = estimate_sections(sections)
    for name in ("system", "scenario", "ontology"):
        assert measured[name] <= SECTION_CAPS[name], f"{scenario_id} {name} 섹션 초과"
    # 온톨로지 요약은 v0.1의 344토큰에서 165 아래로 재작성됐다(§7.3 L0).
    assert measured["ontology"] <= SECTION_CAPS["ontology"]
    assert snapshot.ontology is not None
    assert estimate_tokens(snapshot.ontology.brief()) <= SECTION_CAPS["ontology"]


def adapter_sections(snapshot: FogOfWarSnapshot) -> dict[str, str]:
    return dict(_adapter(snapshot.side, snapshot).prompt_sections(snapshot))
