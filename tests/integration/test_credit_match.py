"""통합: 결정 단위 신용 아티팩트 — 같은 시드 2회 비트 동일·행 수·다이제스트 (P4-5, 설계 §9.6).

주장은 세 가지다.

1. 같은 설정·같은 시드 두 판의 `credit.{SIDE}.jsonl`은 **바이트 수준으로 같다**
   (행에 벽시계 값이 없다).
2. 행 수 == 결정 수 — `SKIPPED`도 행을 남긴다.
3. 신용은 **승패와 분리**된다: 이 판은 BLUE가 패배했는데도 BLUE 결정 중 양수 신용이 있다.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from commandgrid.harness.artifacts import ArtifactStore
from commandgrid.harness.credit import RECORD_SCHEMA
from commandgrid.harness.runner import MatchConfig, MatchRunner

MATCH_ID = "m-s7-credit-match"


def _config() -> MatchConfig:
    return MatchConfig(
        match_id=MATCH_ID,
        scenario="sc-east-coast-01",
        seed=7,
        time_limit_ticks=1200,
        beachhead_ticks=400,
        record=True,
        speed=0,
        pacing_ms=1,
    )


def _run(root: Path) -> tuple[MatchRunner, ArtifactStore]:
    runner = MatchRunner(_config(), artifacts_root=root)
    runner.run()
    return runner, ArtifactStore(root, MATCH_ID)


def _rows(text: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_credit_rows_are_reproducible(tmp_path: Path) -> None:
    first, first_store = _run(tmp_path / "a")
    second, second_store = _run(tmp_path / "b")
    for side in ("BLUE", "RED"):
        assert first_store.read_credit(side) == second_store.read_credit(side)
    assert first.metrics()["credit"]["digest"] == second.metrics()["credit"]["digest"]


def test_row_count_equals_decision_count(tmp_path: Path) -> None:
    _runner, store = _run(tmp_path)
    metrics = store.read_json("metrics.json")
    rows = _rows(store.read_credit("BLUE")) + _rows(store.read_credit("RED"))
    assert len(rows) == sum(metrics["decisions"].values())
    assert {row["side"] for row in rows} == {"BLUE", "RED"}


def test_digest_matches_the_file_bytes(tmp_path: Path) -> None:
    _runner, store = _run(tmp_path)
    credit = store.read_json("metrics.json")["credit"]
    for side in ("BLUE", "RED"):
        digest = hashlib.sha256(store.read_credit(side).encode("utf-8")).hexdigest()
        assert credit["digest"][side] == digest
    assert credit["schema"] == RECORD_SCHEMA
    assert store.read_json("manifest.json")["credit"]["schema"] == RECORD_SCHEMA


def test_losing_side_keeps_positive_decisions(tmp_path: Path) -> None:
    """BLUE가 패배한 판에도 BLUE의 좋은 결정은 양수다 — 신용은 결과 1비트가 아니다(§9.1)."""
    runner, store = _run(tmp_path)
    assert runner.world.winner == "RED"
    blue = _rows(store.read_credit("BLUE"))
    assert blue
    assert any(int(row["credit_milli"]) > 0 for row in blue)  # type: ignore[call-overload]
    summary = store.read_json("metrics.json")["credit"]
    assert summary["samples"] > 0
    assert summary["by_side"]["BLUE"] is not None


def test_report_states_credit_means(tmp_path: Path) -> None:
    _runner, store = _run(tmp_path)
    report = (store.root / "report.md").read_text(encoding="utf-8")
    assert "credit.mean_milli" in report
