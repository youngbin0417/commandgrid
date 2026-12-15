"""통합: 단일 C2 좌석 교전 — 결정론·좌석 기록·호출 수 540/120 (P4-2, 설계 §4.1·§4.9, N-27)."""

from __future__ import annotations

from pathlib import Path

from commandgrid.core.agents import AgentDescriptor
from commandgrid.core.orders import Order
from commandgrid.core.tick import step
from commandgrid.harness.replay import verify_replay
from commandgrid.harness.runner import MatchConfig, MatchRunner
from commandgrid.harness.scheduler import AgentScheduler
from commandgrid.harness.seat import C2_CADENCE_TICKS, c2_seat, scheduled_calls
from commandgrid.scenarios import build_beachhead_scenario

C2_ORDER_KINDS = {
    "move",
    "attack",
    "defend",
    "support_fire",
    "resupply",
    "recon",
    "jam",
    "withdraw",
    "hold",
    "sortie",
    "naval_gunfire",
}


class IdleAgent:
    """관측을 세기만 하고 명령을 내지 않는 어댑터.

    호출 수 계약(cadence와 길이)을 세계의 조기 종료와 분리해 재기 위한 것이다. 룰봇 교전은
    전멸로 일찍 끝나므로 27,000틱 지평의 호출 수를 그대로 볼 수 없다.
    """

    def __init__(self, side: str) -> None:
        self.side = side
        self.seen: list[int] = []

    def describe(self) -> AgentDescriptor:
        return AgentDescriptor(
            agent_id=f"idle-{self.side.lower()}", kind="RULE_BOT", max_latency_ms=200
        )

    def observe(self, snapshot: object) -> list[Order]:
        self.seen.append(snapshot.tick)
        return []


def _config(**overrides: object) -> MatchConfig:
    base: dict[str, object] = {
        "seed": 7,
        "time_limit_ticks": 600,
        "beachhead_ticks": 300,
        "record": False,
        "speed": 0,
    }
    return MatchConfig(**{**base, **overrides})  # type: ignore[arg-type]


# ---------- 결정론 ----------


def test_single_seat_engagement_is_deterministic() -> None:
    """같은 시드 두 번 → 같은 상태 해시(1좌석 교전 결정론 재현)."""

    def run() -> str:
        return MatchRunner(_config()).run().state_hash

    assert run() == run()


def test_seed_changes_the_outcome() -> None:
    assert MatchRunner(_config(seed=7)).run().state_hash != (
        MatchRunner(_config(seed=11)).run().state_hash
    )


# ---------- 좌석 기록 ----------


def test_manifest_records_one_seat_per_side(tmp_path: Path) -> None:
    runner = MatchRunner(_config(record=True), artifacts_root=tmp_path / "runs")
    runner.run()
    store = runner.artifacts
    assert store is not None
    manifest = store.read_json("manifest.json")
    assert manifest["seat_mode"] == "c2"
    agents = manifest["agents"]
    assert [(agent["side"], agent["seat_id"]) for agent in agents] == [
        ("BLUE", "BLUE:TOC-C2"),
        ("RED", "RED:TOC-C2"),
    ]
    for agent in agents:
        assert agent["role"] == "COMMANDER"  # 프로토콜 역할은 호환 유지
        assert agent["cadence_ticks"] == C2_CADENCE_TICKS == 50
        assert agent["deadline_ticks"] == 20
        assert agent["fallback_seat"] is True
        assert agent["seat_spec"]["formation_id"] is None  # COP(전구)
        assert len(agent["seat_spec"]["allowed_orders"]) == 11
        assert agent["seat_spec"]["max_orders"] == 12
        assert agent["seat_spec"]["valid_ticks"] == 20

    metrics = runner.metrics()
    assert metrics["seats"]["mode"] == "c2"
    assert metrics["seats"]["per_side"] == 1
    assert metrics["seats"]["calls"] == {
        "BLUE": scheduled_calls(metrics["ticks"], 50),
        "RED": scheduled_calls(metrics["ticks"], 50),
    }
    assert metrics["fallback"]["decisions"] == 0  # 룰봇은 시간 초과를 내지 않는다


def test_integrated_seat_issues_more_than_the_legacy_commander(tmp_path: Path) -> None:
    """한 좌석이 기동·화력·전자전을 함께 낸다 — 역할별 좌석이 사라진 결과다."""
    runner = MatchRunner(
        _config(record=True, time_limit_ticks=1_200, beachhead_ticks=600),
        artifacts_root=tmp_path / "runs",
    )
    runner.run()
    store = runner.artifacts
    assert store is not None
    kinds = {row["order"]["kind"] for row in store.read_orders() if row["status"] == "ACCEPT"}
    assert {"move", "attack", "support_fire", "jam", "hold"} <= kinds
    assert kinds <= C2_ORDER_KINDS


def test_single_seat_match_replays(tmp_path: Path) -> None:
    runner = MatchRunner(_config(record=True), artifacts_root=tmp_path / "runs")
    runner.run()
    store = runner.artifacts
    assert store is not None
    verification = verify_replay(store)
    assert verification.ok, verification.as_dict()


# ---------- 호출 수 ----------


def _stepped_idle_calls(ticks: int) -> dict[str, int]:
    """세계를 매 틱 전진시키며 좌석만 돌린다(6,000틱)."""
    world = build_beachhead_scenario(seed=7)
    agents = {side: IdleAgent(side) for side in ("BLUE", "RED")}
    scheduler = AgentScheduler([c2_seat(side).to_slot(agent) for side, agent in agents.items()])
    for _ in range(ticks):
        decisions = scheduler.trigger(world)
        world = step(world, [order for decision in decisions for order in decision.orders])
    assert world.tick == ticks
    return {side: len(agent.seen) for side, agent in agents.items()}


def _horizon_idle_calls(ticks: int, *, block: int = C2_CADENCE_TICKS) -> dict[str, int]:
    """27,000틱 지평을 due 틱 블록으로 훑는다(호출 수는 cadence·길이에만 달린다)."""
    world = build_beachhead_scenario(seed=7)
    agents = {side: IdleAgent(side) for side in ("BLUE", "RED")}
    scheduler = AgentScheduler([c2_seat(side).to_slot(agent) for side, agent in agents.items()])
    for start in range(0, ticks, block):
        scheduler.trigger(world.model_copy(update={"tick": start}))
    return {side: len(agent.seen) for side, agent in agents.items()}


def test_calls_per_side_at_ten_minutes_are_120() -> None:
    """10분(6,000틱)·cadence 50 → 진영당 120회(설계 §4.9)."""
    assert _stepped_idle_calls(6_000) == {"BLUE": 120, "RED": 120}


def test_calls_per_side_at_forty_five_minutes_are_540() -> None:
    """45분(27,000틱)·cadence 50 → 진영당 540회(설계 §4.9)."""
    assert _horizon_idle_calls(27_000) == {"BLUE": 540, "RED": 540}


def test_rulebot_match_call_count_follows_the_schedule() -> None:
    """룰봇 교전은 전멸로 일찍 끝난다 — 그래도 센 호출은 그 틱까지의 스케줄과 정확히 같다."""
    runner = MatchRunner(_config(time_limit_ticks=27_000))
    result = runner.run()
    metrics = runner.metrics()
    expected = scheduled_calls(result.ticks, 50)
    assert metrics["seats"]["calls"] == {"BLUE": expected, "RED": expected}
    assert all(agent["calls"] == agent["scheduled_calls"] for agent in metrics["seats"]["agents"])
    assert result.ticks < 27_000, "룰봇 교전이 45분을 다 채웠다 — 계약 확인이 아니라 우연이다"
