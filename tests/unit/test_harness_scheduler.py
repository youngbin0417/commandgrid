"""단위: 스케줄러 — cadence·인라인 결정·스레드 데드라인 폐기·예산 차단·오류 기록."""

from __future__ import annotations

import threading

from commandgrid.agents.llm import CallUsage
from commandgrid.core.agents import AgentDescriptor, AgentQuota
from commandgrid.core.ids import sector
from commandgrid.core.orders import MoveOrder
from commandgrid.harness.budget import BudgetTracker
from commandgrid.harness.scheduler import AgentScheduler, AgentSlot
from commandgrid.scenarios import build_beachhead_scenario


class StaticAgent:
    """고정 명령을 돌려주는 어댑터. 관측 틱을 기록한다."""

    def __init__(self, *, max_latency_ms: int = 100) -> None:
        self.seen: list[int] = []
        self._max_latency_ms = max_latency_ms
        self._calls = 0

    def describe(self) -> AgentDescriptor:
        return AgentDescriptor(
            agent_id="static-bot", kind="RULE_BOT", max_latency_ms=self._max_latency_ms
        )

    def observe(self, snapshot):
        self._calls += 1
        self.seen.append(snapshot.tick)
        return [
            MoveOrder(
                order_id=f"ord-{snapshot.tick:06d}-{self._calls:03d}",
                side="BLUE",
                issuer="BOT",
                issued_at_tick=snapshot.tick,
                expires_at_tick=snapshot.tick + 60,
                unit_id="BLU-INF-101",
                to=sector(6, 8),
            )
        ]

    def take_usage(self) -> tuple[int, int]:
        return (10, 5)


class SlowAgent(StaticAgent):
    def __init__(self) -> None:
        super().__init__(max_latency_ms=100)
        self.release = threading.Event()
        self.started = threading.Event()

    def observe(self, snapshot):
        self.started.set()
        self.release.wait(timeout=5.0)
        return super().observe(snapshot)


class BrokenAgent(StaticAgent):
    def observe(self, snapshot):
        raise RuntimeError("adapter exploded")


def _slot(agent, *, cadence: int = 10, side: str = "BLUE") -> AgentSlot:
    return AgentSlot.for_agent(agent, side, "BATTALION", cadence_ticks=cadence)


def test_cadence_gates_observations() -> None:
    agent = StaticAgent()
    scheduler = AgentScheduler([_slot(agent, cadence=10)])
    world = build_beachhead_scenario()
    for tick in (0, 5, 10):
        scheduler.trigger(world.model_copy(update={"tick": tick}))
    assert agent.seen == [0, 10]


def test_inline_decisions_carry_orders_and_charge_budget() -> None:
    agent = StaticAgent()
    tracker = BudgetTracker()
    scheduler = AgentScheduler([_slot(agent)], tracker=tracker)
    decisions = scheduler.trigger(build_beachhead_scenario())
    assert [decision.status for decision in decisions] == ["OK"]
    assert decisions[0].orders and decisions[0].agent_id == "static-bot"
    assert decisions[0].snapshot_tick == 0
    assert tracker.usage("BLUE").calls == 1
    assert tracker.usage("BLUE").tokens_in == 10
    scheduler.close()


def test_adapter_error_becomes_decision_not_crash() -> None:
    scheduler = AgentScheduler([_slot(BrokenAgent())])
    decisions = scheduler.trigger(build_beachhead_scenario())
    assert decisions[0].status == "ERROR"
    assert decisions[0].orders == ()
    assert decisions[0].error is not None and "adapter exploded" in decisions[0].error


def test_budget_exhaustion_skips_observation() -> None:
    agent = StaticAgent()
    tracker = BudgetTracker({"BLUE": AgentQuota(max_calls=1)})
    tracker.charge("BLUE")
    scheduler = AgentScheduler([_slot(agent)], tracker=tracker)
    decisions = scheduler.trigger(build_beachhead_scenario())
    assert [decision.status for decision in decisions] == ["SKIPPED"]
    assert decisions[0].error == "max_calls"
    assert agent.seen == []
    assert tracker.usage("BLUE").exhausted_reasons == ("max_calls",)


def test_threaded_mode_discards_late_result_and_keeps_running() -> None:
    agent = SlowAgent()
    scheduler = AgentScheduler([_slot(agent)], mode="threaded")
    world = build_beachhead_scenario()
    assert scheduler.trigger(world) == ()
    assert agent.started.wait(timeout=2.0)
    assert scheduler.pending_count == 1
    # 데드라인(1틱)을 넘기면 결과를 기다리지 않고 폐기한다.
    decisions = scheduler.collect(2)
    assert [decision.status for decision in decisions] == ["TIMEOUT"]
    assert scheduler.pending_count == 0
    agent.release.set()  # 스레드가 끝나야 인터프리터가 깔끔히 종료된다
    assert scheduler.collect(3) == ()  # 늦게 도착한 결과는 조용히 버려진다
    scheduler.close()


def test_threaded_mode_collects_result_within_deadline() -> None:
    agent = StaticAgent()
    scheduler = AgentScheduler([_slot(agent)], mode="threaded")
    scheduler.trigger(build_beachhead_scenario())
    for tick in range(1, 40):
        decisions = scheduler.collect(tick)
        if decisions:
            assert decisions[0].status == "OK"
            assert decisions[0].orders
            scheduler.close()
            return
        threading.Event().wait(0.005)
    scheduler.close()
    raise AssertionError("threaded decision never collected")


class TimeoutAgent(StaticAgent):
    """데드라인에서 먼저 포기하는 어댑터(LLM 타임아웃)."""

    def observe(self, snapshot):
        raise TimeoutError("model call exceeded 300 ms")


class UsageAgent(StaticAgent):
    """LLM처럼 캐시·지연·폐기를 보고하는 어댑터."""

    def take_usage(self):
        return CallUsage(
            tokens_in=900,
            tokens_out=40,
            cached_tokens_in=768,
            latency_ms=120,
            orders_dropped=2,
            retries=1,
        )


def test_adapter_timeout_is_counted_as_timeout_not_error() -> None:
    tracker = BudgetTracker()
    scheduler = AgentScheduler([_slot(TimeoutAgent())], tracker=tracker)
    decisions = scheduler.trigger(build_beachhead_scenario())
    assert [decision.status for decision in decisions] == ["TIMEOUT"]
    assert decisions[0].orders == ()
    # 실패한 호출도 소비·시도는 기록한다(D-7).
    assert tracker.usage("BLUE").calls == 1


def test_threaded_adapter_timeout_is_counted_as_timeout() -> None:
    scheduler = AgentScheduler([_slot(TimeoutAgent())], mode="threaded")
    scheduler.trigger(build_beachhead_scenario())
    collected = ()
    for tick in range(1, 20):
        collected = scheduler.collect(tick)
        if collected:
            break
    assert [decision.status for decision in collected] == ["TIMEOUT"]
    scheduler.close()


def test_usage_reporter_fills_cache_latency_and_drops() -> None:
    tracker = BudgetTracker()
    scheduler = AgentScheduler([_slot(UsageAgent())], tracker=tracker)
    scheduler.trigger(build_beachhead_scenario())
    usage = tracker.usage("BLUE")
    assert usage.tokens_in == 900
    assert usage.cached_tokens_in == 768
    assert usage.latency_ms_total == 120
    assert usage.orders_dropped == 2
    assert usage.retries == 1
    scheduler.close()
