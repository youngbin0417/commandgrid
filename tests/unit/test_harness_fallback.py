"""단위: 폴백 — 단일 좌석의 안전망은 순수·결정론이며 모델 결정으로 세지 않는다 (§4.11)."""

from __future__ import annotations

from commandgrid.core.agents import AgentDescriptor, AgentQuota
from commandgrid.core.ids import sector
from commandgrid.core.orders import DefendOrder, HoldOrder, MoveOrder, Order, ResupplyOrder
from commandgrid.core.snapshot import SupplyView, build_snapshot
from commandgrid.harness.budget import BudgetTracker
from commandgrid.harness.fallback import (
    FALLBACK_ORDER_OFFSET,
    FALLBACK_STREAK_THRESHOLD,
    fallback_orders,
)
from commandgrid.harness.scheduler import AgentScheduler, AgentSlot
from commandgrid.scenarios import build_beachhead_scenario


class ScriptedAgent:
    """정해진 순서대로 성공/실패하는 어댑터. 폴백 임계·리셋을 재현한다."""

    def __init__(self, outcomes: list[str], *, max_latency_ms: int = 100) -> None:
        self.outcomes = outcomes
        self.seen: list[int] = []
        self._max_latency_ms = max_latency_ms
        self._calls = 0

    def describe(self) -> AgentDescriptor:
        return AgentDescriptor(
            agent_id="scripted-bot", kind="RULE_BOT", max_latency_ms=self._max_latency_ms
        )

    def observe(self, snapshot: object) -> list[Order]:
        tick = snapshot.tick
        self.seen.append(tick)
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        if outcome == "timeout":
            raise TimeoutError("model call exceeded the deadline")
        if outcome == "error":
            raise RuntimeError("adapter exploded")
        self._calls += 1
        return [
            MoveOrder(
                order_id=f"ord-{tick:06d}-{self._calls:03d}",
                side="BLUE",
                issuer="BOT",
                issued_at_tick=tick,
                expires_at_tick=tick + 60,
                unit_id="BLU-INF-101",
                to=sector(6, 8),
            )
        ]


def _c2_slot(agent: ScriptedAgent, *, cadence: int = 10) -> AgentSlot:
    return AgentSlot.for_agent(
        agent,
        "BLUE",
        "COMMANDER",
        cadence_ticks=cadence,
        seat_id="BLUE:TOC-C2",
        fallback=True,
        allowed_orders=None,
    )


def _legacy_slot(agent: ScriptedAgent, *, cadence: int = 10) -> AgentSlot:
    return AgentSlot.for_agent(
        agent,
        "BLUE",
        "COMMANDER",
        cadence_ticks=cadence,
        seat_id="BLUE:COMMANDER",
        fallback=False,
    )


def _run(scheduler: AgentScheduler, ticks: list[int]) -> list[list[object]]:
    world = build_beachhead_scenario(seed=7)
    collected: list[list[object]] = []
    for tick in ticks:
        collected.append(list(scheduler.trigger(world.model_copy(update={"tick": tick}))))
    return collected


# ---------- 폴백 주문 자체 ----------


def test_fallback_is_deterministic_and_labelled_system() -> None:
    world = build_beachhead_scenario(seed=7)
    snapshot = build_snapshot(world, "BLUE", "COMMANDER", allowed_orders=(), max_orders=12)
    first = fallback_orders(snapshot)
    second = fallback_orders(snapshot)
    assert [order.model_dump() for order in first] == [order.model_dump() for order in second]
    assert first, "폴백 주문이 비었다"
    for index, order in enumerate(first):
        assert order.side == "BLUE"
        assert order.issuer == "SYSTEM"  # 모델도 봇도 아니다
        assert order.priority == 2  # 모델 결정(1)보다 후순위
        assert order.order_id == f"ord-{snapshot.tick:06d}-{FALLBACK_ORDER_OFFSET + index:03d}"
        assert order.expires_at_tick > order.issued_at_tick
        assert order.rationale.startswith("deterministic fallback:")
    assert len({order.order_id for order in first}) == len(first)


def test_fallback_holds_units_far_from_objectives_and_defends_close_ones() -> None:
    world = build_beachhead_scenario(seed=7)
    snapshot = build_snapshot(world, "BLUE", "COMMANDER", allowed_orders=(), max_orders=12)
    objectives = [obj.sector for obj in snapshot.objectives]
    orders = fallback_orders(snapshot)
    by_unit = {order.unit_id: order for order in orders}  # type: ignore[attr-defined]
    for unit in snapshot.own_units:
        order = by_unit.get(unit.unit_id)
        assert order is not None, f"{unit.unit_id} 에 폴백 주문이 없다"
        near = any(unit.sector.chebyshev(target) <= 1 for target in objectives)
        if near:
            assert isinstance(order, DefendOrder)
            assert order.sector == unit.sector
        else:
            assert isinstance(order, HoldOrder)


def test_fallback_resupplies_when_the_msr_is_severed() -> None:
    world = build_beachhead_scenario(seed=7)
    base = build_snapshot(world, "BLUE", "COMMANDER", allowed_orders=(), max_orders=12)
    severed = base.model_copy(
        update={
            "supply": (
                SupplyView(
                    route_id="MSR-A",
                    mode="ROAD",
                    status="SEVERED",
                    throughput=0,
                    uptime_ratio_milli=0,
                ),
            )
        }
    )
    orders = fallback_orders(severed, reason="budget_exhausted")
    resupply = [order for order in orders if isinstance(order, ResupplyOrder)]
    suppliers = {order.supplier_id for order in resupply}
    expected = {unit.unit_id for unit in severed.own_units if unit.kind in {"SUPPLY", "ENGINEER"}}
    assert suppliers == expected, "MSR 두절이면 보급·공병이 보급을 잇는다"
    for order in resupply:
        assert order.urgency == "EMERGENCY"
        assert order.receiver_id != order.supplier_id
        assert order.rationale.endswith("budget_exhausted")


def test_fallback_respects_cap_and_human_lock() -> None:
    world = build_beachhead_scenario(seed=7)
    snapshot = build_snapshot(world, "BLUE", "COMMANDER", allowed_orders=(), max_orders=12)
    capped = fallback_orders(snapshot, max_orders=3)
    assert len(capped) == 3
    locked = snapshot.own_units[0].unit_id
    locked_snapshot = snapshot.model_copy(update={"human_controlled": (locked,)})
    assert locked not in {order.unit_id for order in fallback_orders(locked_snapshot)}  # type: ignore[attr-defined]
    assert fallback_orders(snapshot.model_copy(update={"own_units": ()})) == ()


# ---------- 스케줄러 임계 ----------


def test_no_fallback_below_the_three_failure_threshold() -> None:
    scheduler = AgentScheduler([_c2_slot(ScriptedAgent(["timeout", "error"]))])
    collected = _run(scheduler, [0, 10])
    assert [decision.status for group in collected for decision in group] == ["TIMEOUT", "ERROR"]
    assert all(decision.fallback is False for group in collected for decision in group)
    assert all(decision.orders == () for group in collected for decision in group)
    assert all(decision.seat_id == "BLUE:TOC-C2" for group in collected for decision in group)
    assert scheduler.fallback_summary["decisions"] == 0
    scheduler.close()


def test_third_consecutive_failure_hands_command_to_the_fallback() -> None:
    scheduler = AgentScheduler(
        [_c2_slot(ScriptedAgent(["timeout", "timeout", "timeout"]))],
    )
    collected = _run(scheduler, [0, 10, 20])
    decisions = [decision for group in collected for decision in group]
    assert FALLBACK_STREAK_THRESHOLD == 3
    assert [decision.status for decision in decisions] == ["TIMEOUT"] * 3
    assert [decision.fallback for decision in decisions] == [False, False, True]
    assert decisions[-1].orders, "임계를 넘으면 폴백 주문이 나와야 한다"
    assert all(order.issuer == "SYSTEM" for order in decisions[-1].orders)
    summary = scheduler.fallback_summary
    assert summary["decisions"] == 1
    assert summary["by_reason"] == {"timeout_streak": 1}
    assert summary["by_seat"] == {"BLUE:TOC-C2": 1}
    assert scheduler.calls_by_seat == {"BLUE:TOC-C2": 3}
    scheduler.close()


def test_success_resets_the_failure_streak() -> None:
    """연속 실패만 센다 — 중간에 성공하면 다시 3번이 필요하다."""
    outcomes = ["timeout", "timeout", "ok", "timeout", "error", "timeout", "error", "error"]
    scheduler = AgentScheduler([_c2_slot(ScriptedAgent(outcomes))])
    collected = _run(scheduler, [10 * index for index in range(len(outcomes))])
    flags = [decision.fallback for group in collected for decision in group]
    # 성공이 끼면 다시 3번이 필요하다: 1·2 실패 뒤 성공(0으로 리셋) → 4·5 실패 → 6에서야 임계.
    assert flags == [False, False, False, False, False, True, True, True]
    scheduler.close()


def test_legacy_seat_has_no_fallback() -> None:
    """레거시 대조군은 현행 그대로다 — 폴백을 켜면 비교가 아니게 된다."""
    scheduler = AgentScheduler([_legacy_slot(ScriptedAgent(["timeout"] * 5))])
    collected = _run(scheduler, [0, 10, 20, 30, 40])
    decisions = [decision for group in collected for decision in group]
    assert [decision.fallback for decision in decisions] == [False] * 5
    assert all(decision.orders == () for decision in decisions)
    assert scheduler.fallback_summary["decisions"] == 0
    scheduler.close()


def test_budget_exhaustion_falls_back_without_a_model_call() -> None:
    """예산 소진도 같은 폴백이다 — 무료·결정론 주문으로 지휘가 멈추지 않는다(§4.11)."""
    agent = ScriptedAgent([])
    tracker = BudgetTracker({"BLUE": AgentQuota(max_calls=1)})
    tracker.charge("BLUE")
    scheduler = AgentScheduler([_c2_slot(agent)], tracker=tracker)
    decisions = _run(scheduler, [0])[0]
    assert [decision.status for decision in decisions] == ["SKIPPED"]
    assert decisions[0].error == "max_calls"
    assert decisions[0].fallback is True
    assert decisions[0].orders
    assert agent.seen == [], "예산이 막히면 모델을 부르지 않는다"
    assert scheduler.calls_by_seat == {}
    assert scheduler.fallback_summary["by_reason"] == {"budget_exhausted": 1}
    scheduler.close()
