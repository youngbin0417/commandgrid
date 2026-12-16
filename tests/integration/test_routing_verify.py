"""통합: 아티팩트 검증 — 라우팅 조인·신용 재계산이 **깨진 파일을 잡아내는지** (P4-4, §8.6·§9.6).

검증기가 늘 통과하면 검증이 아니다. 그래서 좋은 판에서 통과하는 것과 함께, 라우팅 행 하나를
지우거나 신용 행을 바꿔 넣었을 때 **실패하는지**를 같이 본다.
"""

from __future__ import annotations

import json
from pathlib import Path

from commandgrid.harness.artifacts import ArtifactStore
from commandgrid.harness.runner import MatchConfig, MatchRunner
from commandgrid.harness.verify import recompute_credit, verify_routing

MATCH_ID = "m-s7-verify-run"


def _store(tmp_path: Path) -> ArtifactStore:
    config = MatchConfig(
        match_id=MATCH_ID,
        scenario="sc-east-coast-01",
        seed=7,
        time_limit_ticks=1200,
        beachhead_ticks=400,
        speed=0,
        pacing_ms=1,
        routing={"prior_p95_ms": {"fast": 300, "deep": 900}},
    )
    MatchRunner(config, artifacts_root=tmp_path).run()
    return ArtifactStore(tmp_path, MATCH_ID)


def test_routing_rows_pass_the_join_checks(tmp_path: Path) -> None:
    verification = verify_routing(_store(tmp_path))
    assert verification.ok is True
    assert verification.rows > 0
    assert verification.problems == ()
    assert set(verification.decisions) == {"BLUE", "RED"}


def test_credit_recomputes_from_the_artifacts(tmp_path: Path) -> None:
    """결정 경계를 `routing.jsonl`에서 되살려 신용을 다시 계산해도 바이트가 같다(§9.6)."""
    recheck = recompute_credit(_store(tmp_path))
    assert recheck.ok is True
    assert recheck.rows == {"BLUE": 24, "RED": 24}
    assert set(recheck.mismatched.values()) == {None}


def test_missing_routing_row_is_reported(tmp_path: Path) -> None:
    store = _store(tmp_path)
    rows = store.read_routing()
    text = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows[1:])
    store.write_routing(text)
    verification = verify_routing(store)
    assert verification.ok is False
    assert any("credit rows vs" in problem for problem in verification.problems)


def test_tampered_credit_file_is_reported(tmp_path: Path) -> None:
    store = _store(tmp_path)
    rows = [json.loads(line) for line in store.read_credit("BLUE").splitlines() if line.strip()]
    rows[0]["late"] = 1 - int(rows[0]["late"])
    text = "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)
    store.write_credit("BLUE", text)
    recheck = recompute_credit(store)
    assert recheck.ok is False
    assert recheck.mismatched["BLUE"] is not None
    assert recheck.mismatched["RED"] is None


def test_missing_routing_file_blocks_credit_recompute(tmp_path: Path) -> None:
    store = _store(tmp_path)
    (store.root / "routing.jsonl").unlink()
    assert verify_routing(store).ok is False
    recheck = recompute_credit(store)
    assert recheck.ok is False
    assert "routing.jsonl" in recheck.reason
