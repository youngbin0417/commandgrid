"""단위: 승인 대기·직전 기각이 라우터와 스케줄러에 **실제로** 닿는가 (설계 §8.1·§8.3, P4-6).

P4-4는 `RouterContext.approval_pending` 필드만 만들어 두고 하네스가 `0`을 넘겼다. P4-6은 그 배관을
연결한다 — 보류 중인 COA 항이 있으면 라우터는 `deep`로 올리지 않고(승인 없이 결론을 바꾸지 않는다),
직전 기각은 긴급도 항 `operator_override_last`로 올라간다.
"""

from __future__ import annotations

from typing import Any

from commandgrid.agents.league.router import UrgencySignals, urgency_terms
from commandgrid.core.agents import AgentDescriptor
from commandgrid.core.orders import Order
from commandgrid.core.snapshot import FogOfWarSnapshot
from commandgrid.harness.approval import ApprovalQueue, ApprovalSpec
from commandgrid.harness.scheduler import AgentScheduler
from commandgrid.harness.seat import c2_seat
from commandgrid.harness.tier import (
    RoutingSpec,
    SeatTierState,
    TierSpec,
    build_tier_binding,
    plan_for,
)
from commandgrid.scenarios import build_beachhead_scenario

BLUE_UNIT = "BLU-INF-101"
BLUE_ART = "BLU-ART-101"
ZONE = (9, 7)


def _snapshot() -> FogOfWarSnapshot:
    return c2_seat("BLUE").snapshot(build_beachhead_scenario(seed=7))


def _envelope() -> dict[str, Any]:
    return {
        "intent": {"statement": "hold", "revision": 1, "priorities": ["obj:OBJ-BH-01"]},
        "actions": [
            {"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 6, "y": 10}},
            {"kind": "support_fire", "battery_id": BLUE_ART, "target": {"x": 9, "y": 7}},
        ],
    }


def _binding(deep_min_urgency: int = 1):
    agent = EnvelopeAgent(_envelope())
    return build_tier_binding(
        agents={"fast": agent, "deep": agent},
        settings=RoutingSpec(
            prior_p95_ms={"fast": 600, "deep": 900}, deep_min_urgency=deep_min_urgency
        ),
        deadline_ms=2000,
        specs={"fast": TierSpec(), "deep": TierSpec()},
        cost_of=lambda tier, tokens: 100 if tier == "fast" else 400,
    )


class EnvelopeAgent:
    """COA 봉투를 붙잡아 두었다가 `take_coa()`로 내주는 최소 어댑터(경계 계약과 같은 규약)."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload
        self._pending: dict[str, Any] | None = None

    def describe(self) -> AgentDescriptor:
        return AgentDescriptor(agent_id="coa-stub-blue", kind="RULE_BOT", max_latency_ms=200)

    def observe(self, snapshot: FogOfWarSnapshot) -> list[Order]:
        assert snapshot.side == "BLUE"
        self._pending = dict(self._payload)
        return []

    def take_coa(self) -> dict[str, Any] | None:
        payload, self._pending = self._pending, None
        return payload


def _plan(*, approval_pending: int, urgency_signal: bool):
    binding = _binding()
    slot = c2_seat("BLUE").to_slot(binding.agents["fast"])
    return plan_for(
        slot=slot,
        binding=binding,
        snapshot=_snapshot(),
        state=SeatTierState(orders_last_2=[0, 0]),
        budget_micro_left=None,
        approval_pending=approval_pending,
        operator_override_last=urgency_signal,
    )


def test_pending_approval_keeps_the_router_on_fast() -> None:
    # 무명령(긴급도 1)이 임계(1)를 넘으므로 대기 중이 아니면 `deep`로 올라간다.
    free = _plan(approval_pending=0, urgency_signal=False)
    assert free.tier == "deep"
    assert free.reason == "deep_urgency"
    waiting = _plan(approval_pending=1, urgency_signal=False)
    assert waiting.tier == "fast"
    assert waiting.reason == "fast_prior_fits"
    assert waiting.fallback_tier is None


def test_pending_approval_does_not_escalate_after_timeouts() -> None:
    binding = _binding()
    slot = c2_seat("BLUE").to_slot(binding.agents["fast"])
    state = SeatTierState(consecutive_timeouts=3, orders_last_2=[0, 0])
    plan = plan_for(
        slot=slot,
        binding=binding,
        snapshot=_snapshot(),
        state=state,
        budget_micro_left=None,
        approval_pending=2,
    )
    assert plan.tier == "fast"


def test_operator_override_last_feeds_the_urgency_terms() -> None:
    base = urgency_terms(UrgencySignals())
    flagged = urgency_terms(UrgencySignals(operator_override_last=True))
    assert "operator_override_last" not in base
    assert "operator_override_last" in flagged


def test_scheduler_gates_the_decision_and_records_the_coa() -> None:
    queue = ApprovalQueue(
        ApprovalSpec(enabled=True, policy="A-2", restricted_zones=[ZONE], timeout_ticks=60),
        match_id="m-s7-approval-router",
    )
    agent = EnvelopeAgent(_envelope())
    slot = c2_seat("BLUE").to_slot(agent)
    scheduler = AgentScheduler((slot,), mode="inline", approval=queue)
    world = build_beachhead_scenario(seed=7)
    decisions = scheduler.trigger(world)
    assert len(decisions) == 1
    decision = decisions[0]
    assert decision.coa_id == "coa-000000-01"
    assert decision.coa_actions == 2
    assert decision.approval_held == 1
    assert decision.approval_required is True
    assert decision.approval_triggers == ("fires_in_restricted_zone",)
    assert [order.kind for order in decision.orders] == ["move"]
    assert queue.pending_count("BLUE") == 1
    assert queue.coa_rows("BLUE")


def test_scheduler_without_approval_queue_leaves_the_coa_fields_empty() -> None:
    agent = EnvelopeAgent(_envelope())
    slot = c2_seat("BLUE").to_slot(agent)
    scheduler = AgentScheduler((slot,), mode="inline")
    decisions = scheduler.trigger(build_beachhead_scenario(seed=7))
    decision = decisions[0]
    assert decision.coa_id == ""
    assert decision.approval_held == 0
    assert decision.orders == ()
