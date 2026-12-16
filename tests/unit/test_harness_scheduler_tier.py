"""단위: 스케줄러의 2티어 분기 — 실제로 어느 어댑터가 불렸는가 (P4-4, 설계 §8.3).

라우터 단위 테스트가 "무엇을 고르는가"를 본다면, 이 파일은 **고른 어댑터가 실제로 불렸는지**를
본다. 티어가 행에만 적히고 호출은 한쪽으로만 가는 배관은 통과하면 안 된다.
"""

from __future__ import annotations

from dataclasses import replace

from commandgrid.agents.rulebot import RuleBotAdapter
from commandgrid.core.agents import AgentQuota
from commandgrid.core.world import WorldState
from commandgrid.harness.budget import BudgetTracker, PriceCard
from commandgrid.harness.scheduler import AgentScheduler
from commandgrid.harness.seat import c2_seat
from commandgrid.harness.tier import RoutingSpec, TierSpec, build_tier_binding
from commandgrid.scenarios import build_beachhead_scenario


def _world(*, severed: bool) -> WorldState:
    world = build_beachhead_scenario(seed=7)
    if not severed:
        return world
    units = tuple(
        unit.model_copy(update={"comms": "SEVERED"}) if unit.side == "BLUE" else unit
        for unit in world.units
    )
    return world.model_copy(update={"units": units})


def _slot(
    *,
    settings: RoutingSpec | None = None,
    specs: dict[str, TierSpec] | None = None,
    tracker: BudgetTracker | None = None,
):  # type: ignore[no-untyped-def]
    seat = c2_seat("BLUE")
    fast = RuleBotAdapter("BLUE", agent_id="fast-bot")
    deep = RuleBotAdapter("BLUE", agent_id="deep-bot")
    price = tracker.price if tracker is not None else PriceCard()

    def cost_of(tier: str, max_output_tokens: int) -> int:
        if not price.configured:
            return 0
        return price.cost_micro(tokens_in=2200, tokens_out=max_output_tokens)

    binding = build_tier_binding(
        agents={"fast": fast, "deep": deep},
        settings=settings or RoutingSpec(prior_p95_ms={"fast": 300, "deep": 900}),
        deadline_ms=2000,
        specs=specs or {},
        cost_of=cost_of,  # type: ignore[arg-type]
    )
    return replace(seat.to_slot(fast), tiers=binding)


def test_urgent_moment_calls_the_deep_adapter() -> None:
    """통신 두절 모멘트에서 실제로 `deep` 어댑터가 불린다 — 행만 deep인 배관은 실패한다."""
    scheduler = AgentScheduler([_slot()], mode="inline")
    decisions = scheduler.trigger(_world(severed=True))
    assert len(decisions) == 1
    assert decisions[0].tier == "deep"
    assert decisions[0].plan is not None
    assert decisions[0].plan.reason == "deep_urgency"
    assert scheduler.tier_calls == {"BLUE:TOC-C2": {"deep": 1}}


def test_quiet_moment_calls_the_fast_adapter() -> None:
    scheduler = AgentScheduler([_slot()], mode="inline")
    decisions = scheduler.trigger(_world(severed=False))
    assert decisions[0].tier == "fast"
    assert scheduler.tier_calls == {"BLUE:TOC-C2": {"fast": 1}}


def test_budget_guard_keeps_the_fast_adapter_and_records_the_reason() -> None:
    """`deep`을 살 돈이 없으면 `fast`가 불리고, 사유가 `budget_guard`로 남는다(§8.3 3)."""
    price = PriceCard(usd_micro_per_1k_in=140, usd_micro_per_1k_out=280)
    tracker = BudgetTracker(
        {"BLUE": AgentQuota(max_cost_usd_micro=1000), "RED": AgentQuota()}, price=price
    )
    specs = {"fast": TierSpec(max_output_tokens=800), "deep": TierSpec(max_output_tokens=4096)}
    scheduler = AgentScheduler(
        [_slot(specs=specs, tracker=tracker)], mode="inline", tracker=tracker
    )
    decisions = scheduler.trigger(_world(severed=True))
    assert decisions[0].tier == "fast"
    assert decisions[0].plan is not None
    assert decisions[0].plan.reason == "budget_guard"
    assert scheduler.tier_calls == {"BLUE:TOC-C2": {"fast": 1}}


def test_no_tier_fits_skips_the_call_and_keeps_a_row() -> None:
    """후보 티어가 없으면 모델을 부르지 않고 `SKIPPED`/`no_tier_fits`로 남긴다(§8.5)."""
    settings = RoutingSpec(prior_p95_ms={"fast": 1900, "deep": 1950})
    scheduler = AgentScheduler([_slot(settings=settings)], mode="inline")
    decisions = scheduler.trigger(_world(severed=True))
    assert decisions[0].status == "SKIPPED"
    assert decisions[0].tier == "none"
    assert decisions[0].error == "no_tier_fits"
    assert scheduler.tier_calls.get("BLUE:TOC-C2", {}) == {}  # 티어 호출 0


def test_single_tier_slot_still_reports_fixed() -> None:
    """라우팅이 꺼진 좌석은 예전 그대로 `tier="fixed"`로 기록된다(하위 호환)."""
    seat = c2_seat("BLUE")
    scheduler = AgentScheduler([seat.to_slot(RuleBotAdapter("BLUE"))], mode="inline")
    decisions = scheduler.trigger(_world(severed=False))
    assert decisions[0].tier == "fixed"
    assert decisions[0].plan is None
