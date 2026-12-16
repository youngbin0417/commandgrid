"""통합: 하네스 — 매치 실행·아티팩트·결정론·리플레이 검증·예산 (SPEC P1-1, P1-7, D-7)."""

from __future__ import annotations

from pathlib import Path

from commandgrid.harness.replay import verify_replay
from commandgrid.harness.runner import MatchConfig, MatchRunner


def _config(tmp_path: Path, **overrides: object) -> MatchConfig:
    base = {
        "seed": 7,
        "time_limit_ticks": 300,
        "beachhead_ticks": 150,
        "record": True,
        "speed": 0,
    }
    return MatchConfig(**{**base, **overrides})  # type: ignore[arg-type]


def test_match_runs_to_limit_and_writes_artifacts(tmp_path: Path) -> None:
    runner = MatchRunner(_config(tmp_path), artifacts_root=tmp_path / "runs")
    result = runner.run()

    assert result.ticks == 300
    assert result.phase == "ENDED"
    assert result.state_hash
    store = runner.artifacts
    assert store is not None
    for name in ("manifest.json", "result.json", "metrics.json", "report.md"):
        assert store.exists(name), name
    manifest = store.read_json("manifest.json")
    assert manifest["seed"] == 7
    assert manifest["protocol_version"] == 1
    assert manifest["agents"] and manifest["scheduler_mode"] == "inline"
    hashes = store.read_hashes()
    assert [entry["tick"] for entry in hashes["entries"]] == [100, 200, 300]
    assert hashes["final"]["hash"] == result.state_hash
    assert len(store.read_orders()) > 0
    metrics = store.read_json("metrics.json")
    assert metrics["ticks"] == 300
    assert 0.0 <= metrics["order_validity"] <= 1.0
    assert metrics["budget"][0]["exhausted_reasons"] == []
    # 비용은 마이크로가 권위 값이고, 표시용 USD도 함께 실린다(웹 HUD·리포트가 같은 값을 쓴다).
    assert metrics["budget"][0]["cost_usd_micro"] == 0
    assert metrics["budget"][0]["cost_usd"] == 0.0
    assert metrics["llm"]["BLUE"]["cost_usd_micro"] == 0


def test_same_seed_same_hash_through_harness(tmp_path: Path) -> None:
    def run() -> tuple[str, list[int]]:
        runner = MatchRunner(_config(tmp_path / "a", record=False), artifacts_root=tmp_path / "a")
        result = runner.run()
        return result.state_hash, [entry for entry in range(runner.world.tick)]

    first, _ = run()
    second, _ = run()
    assert first == second


def test_different_seed_differs_through_harness(tmp_path: Path) -> None:
    def run(seed: int) -> str:
        runner = MatchRunner(
            _config(tmp_path / str(seed), seed=seed, record=False),
            artifacts_root=tmp_path / str(seed),
        )
        return runner.run().state_hash

    assert run(7) != run(11)


def test_replay_verification_matches_hash_chain(tmp_path: Path) -> None:
    runner = MatchRunner(_config(tmp_path), artifacts_root=tmp_path / "runs")
    runner.run()
    store = runner.artifacts
    assert store is not None
    verification = verify_replay(store)
    assert verification.ok, verification.as_dict()
    assert verification.checked_hashes == 4
    assert verification.ticks == 300


def test_human_override_survives_replay(tmp_path: Path) -> None:
    """인간 잠금은 세계 상태에 들어간다 — 잠금 로그가 없으면 해시가 어긋난다."""
    runner = MatchRunner(_config(tmp_path, record=True), artifacts_root=tmp_path / "runs")
    for _ in range(20):
        runner.advance()
    accepted = runner.submit_human_order(
        side="BLUE",
        payload={"kind": "move", "unit_id": "BLU-INF-101", "to": {"x": 6, "y": 8}},
    )
    assert accepted["status"] == "ACCEPT"
    runner.claim_override(side="BLUE", unit_id="BLU-ARM-101")
    runner.run()
    store = runner.artifacts
    assert store is not None
    assert store.read_locks(), "잠금 전이가 기록되어야 한다"
    verification = verify_replay(store)
    assert verification.ok, verification.as_dict()
    assert runner.metrics()["human"]["orders"] == 1


def test_stop_request_records_stopped_match(tmp_path: Path) -> None:
    runner = MatchRunner(_config(tmp_path, record=True), artifacts_root=tmp_path / "runs")
    runner.request_stop()
    result = runner.run()
    assert result.stopped is True
    assert result.end_reason == "stopped"
    assert result.phase != "ENDED"
    store = runner.artifacts
    assert store is not None
    assert store.read_json("result.json")["stopped"] is True


def test_budget_cap_skips_further_observations(tmp_path: Path) -> None:
    config = _config(tmp_path, record=False)
    config = config.model_copy(
        update={"budget": config.budget.model_copy(update={"max_calls_per_side": 2})}
    )
    runner = MatchRunner(config, artifacts_root=tmp_path / "runs")
    runner.run()
    metrics = runner.metrics()
    assert metrics["decisions"].get("SKIPPED", 0) > 0
    usage = {row["side"]: row for row in metrics["budget"]}
    assert usage["BLUE"]["calls"] == 2
    assert usage["BLUE"]["exhausted_reasons"] == ["max_calls"]


def test_threaded_scheduler_keeps_ticks_advancing(tmp_path: Path) -> None:
    config = _config(tmp_path, record=False).model_copy(update={"scheduler_mode": "threaded"})
    runner = MatchRunner(config, artifacts_root=tmp_path / "runs")
    result = runner.run(max_ticks=60)
    assert result.ticks == 60
    # 룰봇은 틱보다 빠르므로 스레드 모드에서도 결정이 회수된다.
    assert runner.metrics()["decisions"].get("OK", 0) > 0


def test_rerunning_same_match_id_replaces_artifacts(tmp_path: Path) -> None:
    """같은 match_id로 다시 돌리면 이전 로그를 덧붙이지 않고 대체한다(리플레이 오염 방지)."""
    root = tmp_path / "runs"
    first = MatchRunner(_config(tmp_path, time_limit_ticks=400), artifacts_root=root)
    first.run()
    first_orders = len(first.artifacts.read_orders())  # type: ignore[union-attr]

    second = MatchRunner(_config(tmp_path, time_limit_ticks=120), artifacts_root=root)
    second.run()
    store = second.artifacts
    assert store is not None
    assert len(store.read_orders()) < first_orders
    assert verify_replay(store).ok


def test_rejected_human_order_only_lowers_its_own_side(tmp_path: Path) -> None:
    """명령 유효율은 진영별로 갈린다(#28) — 한 진영의 거부가 다른 진영을 깎지 않는다."""
    runner = MatchRunner(_config(tmp_path, record=False), artifacts_root=tmp_path / "runs")
    verdict = runner.submit_human_order(
        side="BLUE",
        payload={"kind": "move", "unit_id": "BLU-NOPE-999", "to": {"x": 6, "y": 8}},
    )
    assert verdict["status"] != "ACCEPT"
    metrics = runner.metrics()
    by_side = metrics["orders_by_side"]
    assert by_side["BLUE"]["rejected"] == 1
    assert by_side["RED"]["rejected"] == 0
    assert metrics["order_validity_by_side"]["BLUE"] == 0.0
    assert metrics["order_validity_by_side"]["RED"] == 1.0
