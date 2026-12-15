"""단위: `MatchRunner.run(on_tick=...)` 훅과 판단 지연 계상 (Phase 3).

훅은 Evals의 스크립트 인간이 **서버와 같은 경로**(`submit_human_order`)로 개입하기 위한 것이다.
그래서 훅이 매 틱 정확히 한 번 불리고, 그 안에서 낸 인간 명령이 엔진 판정을 지나는지 확인한다.
"""

from __future__ import annotations

from pathlib import Path

from commandgrid.harness.runner import MatchConfig, MatchRunner


def _config(tmp_path: Path, **overrides: object) -> MatchConfig:
    base: dict[str, object] = {
        "seed": 7,
        "time_limit_ticks": 20,
        "beachhead_ticks": 10,
        "record": True,
        "speed": 0.0,
        "pacing_ms": 1,
    }
    return MatchConfig(**{**base, **overrides})


def test_hook_runs_once_per_tick(tmp_path: Path) -> None:
    seen: list[int] = []
    runner = MatchRunner(_config(tmp_path), artifacts_root=tmp_path / "runs")
    result = runner.run(max_ticks=20, on_tick=lambda r: seen.append(r.world.tick))
    assert seen == list(range(1, result.ticks + 1))


def test_hook_can_submit_human_order(tmp_path: Path) -> None:
    runner = MatchRunner(_config(tmp_path), artifacts_root=tmp_path / "runs")
    verdicts: list[dict[str, object]] = []

    def hook(active: MatchRunner) -> None:
        if active.world.tick != 5:
            return
        unit = sorted(
            unit.unit_id for unit in active.world.units if unit.side == "BLUE" and unit.alive
        )[0]
        verdicts.append(
            active.submit_human_order(side="BLUE", payload={"kind": "hold", "unit_id": unit})
        )

    result = runner.run(max_ticks=20, on_tick=hook)
    assert result.ticks == 20
    assert verdicts and verdicts[0]["status"] == "ACCEPT"
    metrics = runner.metrics()
    assert metrics["human"]["orders"] == 1
    store = runner.artifacts
    assert store is not None
    assert any(row["source"] == "human" for row in store.read_orders())
    assert store.read_locks(), "H-2 잠금이 기록되어야 한다"


def test_metrics_report_decision_latency_per_side(tmp_path: Path) -> None:
    runner = MatchRunner(_config(tmp_path, record=False), artifacts_root=tmp_path / "runs")
    runner.run(max_ticks=10)
    latency = runner.metrics()["decision_latency_ms"]
    assert set(latency) == {"BLUE", "RED"}
    assert latency["BLUE"]["samples"] > 0
    assert latency["BLUE"]["p95"] >= latency["BLUE"]["p50"]
