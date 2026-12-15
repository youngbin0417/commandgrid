"""통합: LLM 어댑터가 낀 매치 — 완주·아티팩트·지표·타임아웃 내성 (Phase 2, [T0] 연동 증거).

스텁 서버는 루프백 HTTP다. 여기서 나오는 `order_validity`·캐시 히트율은 **구조 검증**이지
모델 성능이 아니다(§6.3, N-15).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from commandgrid.harness.runner import AgentSpec, MatchConfig, MatchRunner, SideSpec
from conftest import StubOpenAI, chat_completion


def _reply_for_request(request: dict[str, Any]) -> dict[str, Any]:
    """관측을 받은 좌석이면 자기 첫 유닛에 `hold`. 좌석 모드와 무관하게 같은 규칙이다."""
    try:
        payload = json.loads(request["messages"][1]["content"])
    except (KeyError, IndexError, json.JSONDecodeError):
        return chat_completion('{"orders": []}')
    if not payload.get("own_units"):
        return chat_completion('{"orders": []}')
    unit_id = payload["own_units"][0]["unit_id"]
    return chat_completion(json.dumps({"orders": [{"kind": "hold", "unit_id": unit_id}]}))


def _llm_spec(stub: StubOpenAI, *, timeout_ms: int | None = None) -> AgentSpec:
    return AgentSpec(
        adapter="llm",
        model="stub-model",
        base_url=stub.url,
        timeout_ms=timeout_ms,
        cadence_ticks=30,
    )


def _config(stub: StubOpenAI, tmp_path: Path, **overrides: Any) -> MatchConfig:
    """이 파일의 계약 테스트는 **레거시 3좌석 모드**로 역할 구조(사령관·부대장)를 검증한다.

    단일 C2 좌석의 LLM 경로는 아래 `test_c2_seat_*`가 덮는다 — 기본값이 c2이므로 둘 다 필요하다.
    """
    base: dict[str, Any] = {
        "seed": 7,
        "time_limit_ticks": 150,
        "beachhead_ticks": 75,
        "record": True,
        # LLM은 틱 데드라인을 쓰므로 실시간 배속으로 돌린다. pacing을 줄여 1.5초에 끝낸다.
        "speed": 1.0,
        "pacing_ms": 10,
        "seat_mode": "legacy",
        "sides": {
            "BLUE": SideSpec(commander=_llm_spec(stub), battalion=_llm_spec(stub)),
            "RED": SideSpec(),
        },
    }
    return MatchConfig(**{**base, **overrides})


def test_llm_vs_rulebot_match_completes_with_metrics(
    tmp_path: Path, openai_stub: StubOpenAI
) -> None:
    openai_stub.handler = _reply_for_request
    runner = MatchRunner(_config(openai_stub, tmp_path), artifacts_root=tmp_path / "runs")

    result = runner.run()

    assert result.ticks == 150
    assert result.phase == "ENDED"
    assert openai_stub.requests, "LLM 호출이 한 번도 없었다"

    metrics = runner.metrics()
    assert metrics["orders"]["accepted"] > 0
    assert metrics["orders"]["dropped_by_adapter"] == 0
    assert metrics["order_validity"] >= 0.95
    blue = metrics["llm"]["BLUE"]
    assert blue["calls"] > 0
    assert blue["tokens_in"] > 0
    assert blue["cached_tokens_in"] > 0
    assert blue["cache_hit_ratio"] > 0.5
    assert metrics["llm"]["RED"]["tokens_in"] == 0  # 룰봇은 토큰을 쓰지 않는다

    store = runner.artifacts
    assert store is not None
    manifest = store.read_json("manifest.json")
    # LLM이 있으면 엔진이 기다리지 않도록 threaded로 올라간다(N-19).
    assert manifest["scheduler_mode"] == "threaded"
    assert manifest["scheduler_mode_requested"] == "inline"
    agents = {(a["side"], a["role"]): a for a in manifest["agents"]}
    blue_battalion = agents[("BLUE", "BATTALION")]
    assert blue_battalion["kind"] == "LLM"
    assert blue_battalion["model"] == "stub-model"
    assert blue_battalion["endpoint_host"] == "127.0.0.1"
    assert agents[("RED", "BATTALION")]["kind"] == "RULE_BOT"

    orders = store.read_orders()
    assert orders and all(row["source"] != "human" for row in orders)
    assert any(row["status"] == "ACCEPT" for row in orders)
    written = store.read_json("metrics.json")
    assert written["llm"]["BLUE"]["cached_tokens_in"] == blue["cached_tokens_in"]


def test_match_keeps_running_when_model_is_late(tmp_path: Path, openai_stub: StubOpenAI) -> None:
    """데드라인을 넘긴 응답은 폐기되고 매치는 끝까지 간다(§3.6, N-19)."""
    openai_stub.default = (chat_completion('{"orders": []}'), 0.30)
    runner = MatchRunner(
        _config(openai_stub, tmp_path, time_limit_ticks=100, beachhead_ticks=50),
        artifacts_root=tmp_path / "runs",
    )

    result = runner.run()

    assert result.ticks == 100
    assert result.phase == "ENDED"
    metrics = runner.metrics()
    assert metrics["decisions"].get("TIMEOUT", 0) > 0
    store = runner.artifacts
    assert store is not None
    accepted_sides = {
        row["order"]["side"] for row in store.read_orders() if row["status"] == "ACCEPT"
    }
    assert accepted_sides == {"RED"}  # 늦게 온 BLUE 명령은 하나도 집행되지 않았다
    assert metrics["decisions"]["TIMEOUT"] >= metrics["llm"]["BLUE"]["calls"] // 2


def test_accelerated_mode_refuses_llm_adapters(tmp_path: Path, openai_stub: StubOpenAI) -> None:
    """speed = 0이면 데드라인이 벽시계에서 사라진다 — 조용한 전멸 대신 빨리 실패한다."""
    with pytest.raises(ValueError, match="speed = 0"):
        MatchRunner(_config(openai_stub, tmp_path, speed=0), artifacts_root=tmp_path / "runs")


# ---------- P4-2: 단일 C2 좌석 ----------


def _c2_config(stub: StubOpenAI, tmp_path: Path, **overrides: Any) -> MatchConfig:
    """기본 좌석(c2)으로 LLM을 꽂는다 — 좌석 스펙이 프롬프트·봉투까지 흐르는지 본다."""
    base: dict[str, Any] = {
        "seed": 7,
        "time_limit_ticks": 150,
        "beachhead_ticks": 75,
        "record": True,
        "speed": 1.0,
        "pacing_ms": 10,
        "sides": {
            "BLUE": SideSpec(commander=_llm_spec(stub)),
            "RED": SideSpec(),
        },
    }
    return MatchConfig(**{**base, **overrides})


def test_c2_seat_llm_sees_cop_with_eleven_orders(tmp_path: Path, openai_stub: StubOpenAI) -> None:
    """단일 C2 좌석은 COP(`formation_id=None`)를 보고 11종·12개 상한을 받는다(설계 §4.1)."""
    openai_stub.handler = _reply_for_request
    runner = MatchRunner(_c2_config(openai_stub, tmp_path), artifacts_root=tmp_path / "runs")
    result = runner.run()

    assert result.ticks == 150
    assert openai_stub.requests, "LLM 호출이 없었다"
    payload = json.loads(openai_stub.requests[0]["messages"][1]["content"])
    assert payload["role"] == "COMMANDER"  # 프로토콜 역할은 호환 유지
    assert payload["formation_id"] is None  # 전구(COP)
    assert len(payload["allowed_orders"]) == 11
    assert payload["max_orders"] == 12
    assert payload["valid_until_tick"] == payload["tick"] + 20

    metrics = runner.metrics()
    assert metrics["seats"]["mode"] == "c2"
    assert metrics["seats"]["per_side"] == 1
    assert metrics["llm"]["BLUE"]["calls"] > 0
    assert metrics["fallback"]["decisions"] == 0  # 정상 응답이면 폴백은 없다
    assert metrics["orders"]["accepted"] > 0

    store = runner.artifacts
    assert store is not None
    manifest = store.read_json("manifest.json")
    assert manifest["seat_mode"] == "c2"
    assert [a["seat_id"] for a in manifest["agents"] if a["side"] == "BLUE"] == ["BLUE:TOC-C2"]
    seat = next(a for a in manifest["agents"] if a["seat_id"] == "BLUE:TOC-C2")
    assert seat["role"] == "COMMANDER"
    assert seat["fallback_seat"] is True
    assert seat["seat_spec"]["formation_id"] is None
    assert seat["seat_spec"]["max_orders"] == 12


def test_c2_seat_falls_back_after_three_timeouts(tmp_path: Path, openai_stub: StubOpenAI) -> None:
    """좌석이 하나면 실패 지점도 하나다 — 3연속 타임아웃 뒤 결정론 폴백이 지휘를 잇는다(§4.11)."""
    openai_stub.default = (chat_completion('{"orders": []}'), 0.30)
    runner = MatchRunner(
        _c2_config(openai_stub, tmp_path, time_limit_ticks=250, beachhead_ticks=100),
        artifacts_root=tmp_path / "runs",
    )
    result = runner.run()

    assert result.ticks == 250
    metrics = runner.metrics()
    assert metrics["decisions"].get("TIMEOUT", 0) >= 3
    assert metrics["fallback"]["decisions"] >= 1
    assert metrics["fallback"]["by_reason"] == {"timeout_streak": metrics["fallback"]["decisions"]}
    assert metrics["fallback"]["by_seat"] == {"BLUE:TOC-C2": metrics["fallback"]["decisions"]}
    # 폴백 주문은 모델 결정과 분리해 세고, 엔진에는 정상적으로 도달한다.
    store = runner.artifacts
    assert store is not None
    fallback_rows = [row for row in store.read_orders() if row["order"]["issuer"] == "SYSTEM"]
    assert fallback_rows, "폴백 주문이 아예 없었다"
    assert all(row["status"] == "ACCEPT" for row in fallback_rows)
    assert all(
        row["order"]["rationale"].startswith("deterministic fallback") for row in fallback_rows
    )
