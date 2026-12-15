"""통합: Evals 스위트 한 바퀴 — 스텁 모델·스크립트 인간·리포트 (Phase 3, `[T0]`).

여기서 나오는 토큰·지연·승률은 **스텁 모델**의 값이다. 구조가 도는지 보는 것이지 성능이 아니다
(N-15). 그래서 스위트는 `real = false`, 증거 등급은 `T0`으로 선언한다.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from commandgrid.evals.gate import RealGate
from commandgrid.evals.matrix import MatchupSpec, SuiteSpec
from commandgrid.evals.report import write_report
from commandgrid.evals.runner import EvalRunner
from conftest import StubOpenAI, chat_completion


@pytest.fixture
def stub() -> Iterator[StubOpenAI]:
    server = StubOpenAI()
    server.handler = _reply_for_request
    server.start()
    try:
        yield server
    finally:
        server.close()


def _reply_for_request(request: dict[str, Any]) -> dict[str, Any]:
    """관측을 받은 좌석이면 자기 첫 유닛에 `hold` — 좌석 모드와 무관하게 같은 규칙이다."""
    try:
        payload = json.loads(request["messages"][1]["content"])
    except (KeyError, IndexError, json.JSONDecodeError):
        return chat_completion('{"orders": []}')
    if not payload.get("own_units"):
        return chat_completion('{"orders": []}')
    unit_id = payload["own_units"][0]["unit_id"]
    return chat_completion(json.dumps({"orders": [{"kind": "hold", "unit_id": unit_id}]}))


def _spec(stub: StubOpenAI, **overrides: Any) -> SuiteSpec:
    base: dict[str, Any] = {
        "id": "stub-suite",
        "seeds": (7,),
        "ticks": 60,
        "beachhead_ticks": 30,
        "swap": False,
        "record": True,
        "speed": 1.0,
        "pacing_ms": 10,
        "real": False,
        "evidence": "T0",
        "matchups": (MatchupSpec(name="llm-vs-rb", blue=f"llm:stub@{stub.url}", red="rulebot"),),
        "budget": {
            "max_usd": 0.05,
            "price_usd_milli_per_1k_in": 1,
            "price_usd_milli_per_1k_out": 1,
            "max_calls_per_side": 20,
        },
    }
    return SuiteSpec(**{**base, **overrides})


def test_suite_writes_report_with_metrics_and_no_secrets(stub: StubOpenAI, tmp_path: Path) -> None:
    result = EvalRunner(
        _spec(stub), gate=RealGate.resolve(env={}), runs_root=tmp_path / "runs"
    ).run()

    report = result.report
    summary = report.matchups[0]
    assert summary.n == 1
    assert summary.tokens_in > 0, "스텁 모델 호출이 없었다"
    assert summary.cache_hit_ratio > 0.5
    assert (summary.order_validity.mean or 0.0) > 0.0
    assert summary.cost_usd_milli > 0
    assert report.meta.evidence == "T0"
    assert report.gate.real is False
    assert report.meta.recorded is True

    # 매치 아티팩트가 남는다(§8.1): manifest·metrics·리플레이.
    match_dir = tmp_path / "runs" / summary.matches[0].match_id
    for name in ("manifest.json", "metrics.json", "result.json", "replay/orders.jsonl"):
        assert (match_dir / name).is_file()

    json_path, md_path = write_report(report, tmp_path / "out")
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["meta"]["evidence"] == "T0"
    assert payload["matchups"][0]["tokens_in"] == summary.tokens_in
    markdown = md_path.read_text(encoding="utf-8")
    assert "## 1. 요약" in markdown
    assert "## 4. 한계" in markdown
    assert "comms_resilience" in markdown
    assert "`[T0]`" in markdown
    # 비밀·엔드포인트 경로가 리포트에 새지 않는다(N-13).
    body = markdown + json_path.read_text(encoding="utf-8")
    assert stub.url not in body, "엔드포인트 경로가 리포트에 샜다"
    assert "127.0.0.1" not in body, "리포트에는 호스트조차 필요 없다(매니페스트가 갖는다)"
    manifest = json.loads((match_dir / "manifest.json").read_text(encoding="utf-8"))
    assert any(agent["endpoint_host"] == "127.0.0.1" for agent in manifest["agents"])


def test_llm_metrics_are_not_attributed_to_rulebot(stub: StubOpenAI, tmp_path: Path) -> None:
    result = EvalRunner(
        _spec(stub), gate=RealGate.resolve(env={}), runs_root=tmp_path / "runs"
    ).run()
    row = result.rows[0]
    assert set(row.llm) == {"BLUE"}, "룰봇 진영의 계상은 모델 호출이 아니다"
    standings = {standing.agent: standing for standing in result.report.standings}
    assert standings["rulebot"].tokens_in == 0
    llm_agent = "llm:stub"
    assert standings[llm_agent].matches == 1
    assert standings[llm_agent].tokens_in == row.llm["BLUE"].tokens_in


def test_human_track_records_scripted_intervention(tmp_path: Path) -> None:
    """인간 A/B의 차이는 잠금으로 AI 명령이 거부된 수로 드러난다(H-2)."""
    spec = SuiteSpec(
        id="human-ab",
        seeds=(7,),
        ticks=400,
        beachhead_ticks=200,
        swap=False,
        record=True,
        speed=0.0,
        evidence="T0",
        matchups=(
            MatchupSpec(
                name="rb-vs-rb-human",
                human="scripted",
                human_side="BLUE",
                human_at_ticks=(20,),
            ),
        ),
    )
    result = EvalRunner(spec, gate=RealGate.resolve(env={}), runs_root=tmp_path / "runs").run()
    row = result.rows[0]
    assert row.human.orders == 1
    assert row.human.accepted == 1
    assert row.human_script and row.human_script[0]["status"] == "ACCEPT"

    # H-2: 잠긴 부대는 잠금이 풀릴 때까지 AI 명령이 집행되지 않는다. 룰봇은 `human_controlled`를
    # 보고 스스로 피하므로(프롬프트 규칙) 거부가 아니라 **명령 부재**로 나타난다.
    locked_unit = row.human_script[0]["unit_id"]
    lock_tick = int(row.human_script[0]["tick"])
    orders = (tmp_path / "runs" / row.match_id / "replay" / "orders.jsonl").read_text(
        encoding="utf-8"
    )
    executions = [json.loads(line) for line in orders.splitlines() if line.strip()]
    violations = [
        entry
        for entry in executions
        if entry["source"] == "agent"
        and entry["status"] == "ACCEPT"
        and entry["order"].get("unit_id") == locked_unit
        and lock_tick < int(entry["order"]["issued_at_tick"]) <= lock_tick + 300
    ]
    assert violations == [], "인간 잠금 중에 AI가 그 부대를 지휘했다(H-2 위반)"

    markdown = (write_report(result.report, tmp_path / "out")[1]).read_text(encoding="utf-8")
    assert "인간 트랙(대역)" in markdown


def test_swap_really_puts_a_on_both_seats(stub: StubOpenAI, tmp_path: Path) -> None:
    """스왑은 기록이 아니라 **좌석 배치**다 — 같은 경기를 두 번 돌리면 스왑이 아니다."""
    spec = _spec(stub, seeds=(7,), swap=True)
    result = EvalRunner(spec, gate=RealGate.resolve(env={}), runs_root=tmp_path / "runs").run()
    assert [(row.a_side, row.match_id[-1]) for row in result.rows] == [
        ("BLUE", "b"),
        ("RED", "r"),
    ]
    kinds: dict[str, dict[str, str]] = {}
    for row in result.rows:
        manifest = json.loads(
            (tmp_path / "runs" / row.match_id / "manifest.json").read_text(encoding="utf-8")
        )
        # 기본 좌석(c2)은 진영당 1개이므로 진영→어댑터 종류가 그대로 읽힌다(N-27).
        kinds[row.match_id] = {agent["side"]: agent["kind"] for agent in manifest["agents"]}
    blue_seat, red_seat = result.rows[0].match_id, result.rows[1].match_id
    assert set(kinds[blue_seat]) == {"BLUE", "RED"}, "기본 좌석은 진영당 1개다"
    assert kinds[blue_seat]["BLUE"] == "LLM" and kinds[blue_seat]["RED"] == "RULE_BOT"
    assert kinds[red_seat]["BLUE"] == "RULE_BOT" and kinds[red_seat]["RED"] == "LLM"


def test_rulebot_suite_is_deterministic(tmp_path: Path) -> None:
    """같은 시드·같은 조건이면 결과 수치가 같아야 한다(T0, N-9)."""

    def run_once(root: Path) -> dict[str, Any]:
        spec = SuiteSpec(
            id="det",
            seeds=(7,),
            ticks=300,
            beachhead_ticks=150,
            swap=True,
            record=False,
            speed=0.0,
            evidence="T0",
            matchups=(MatchupSpec(name="rb-vs-rb", blue="rulebot", red="rulebot"),),
        )
        result = EvalRunner(spec, gate=RealGate.resolve(env={}), runs_root=root).run()
        return {
            "wins": result.matchups[0].wins,
            "seat_wins": result.matchups[0].seat_wins,
            "ticks": [row.ticks for row in result.rows],
            "validity": [row.order_validity for row in result.rows],
        }

    assert run_once(tmp_path / "a") == run_once(tmp_path / "b")
