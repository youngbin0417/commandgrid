"""프롬프트 상한의 하네스 경로 — 실제 매치에서 재고, 자르고, 못 자르면 부르지 않는다 (설계 §7).

`[T0]` 스텁 서버만 쓴다. 이 파일이 고정하는 것:

- 기본 상한(2,200)에서 **실제로 전선에 나간 바이트**가 상한 아래다(조립 하드 검사, N-26).
- `metrics.prompt_budget`이 호출 수·절삭·초과를 숨기지 않고 남긴다(§7.4).
- 상한을 낮추면 **모델을 부르지 않고**(HTTP 요청 0) `SKIPPED` + `prompt_over_cap`으로 계상하며,
  단일 C2 좌석은 결정론 폴백으로 지휘를 잇는다(§4.11).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from commandgrid.core.snapshot import estimate_tokens
from commandgrid.harness.prompt_budget import OVER_CAP_REASON, PROMPT_CAP_TOKENS
from commandgrid.harness.runner import AgentSpec, MatchConfig, MatchRunner, SideSpec
from conftest import StubOpenAI, chat_completion, first_unit_id


def _reply_for_request(request: dict[str, Any]) -> dict[str, Any]:
    payload = json.loads(request["messages"][1]["content"])
    unit_id = first_unit_id(payload)
    if unit_id is None:
        return chat_completion('{"orders": []}')
    return chat_completion(json.dumps({"orders": [{"kind": "hold", "unit_id": unit_id}]}))


def _llm_spec(stub: StubOpenAI) -> AgentSpec:
    return AgentSpec(adapter="llm", model="stub-model", base_url=stub.url, timeout_ms=1_500)


def _config(stub: StubOpenAI, **overrides: Any) -> MatchConfig:
    base: dict[str, Any] = {
        "seed": 7,
        "time_limit_ticks": 120,
        "beachhead_ticks": 60,
        "record": True,
        "speed": 1.0,
        "pacing_ms": 10,
        "sides": {"BLUE": SideSpec(commander=_llm_spec(stub)), "RED": SideSpec()},
    }
    return MatchConfig(**{**base, **overrides})


def test_default_cap_keeps_every_sent_prompt_under_the_hard_cap(
    tmp_path: Path, openai_stub: StubOpenAI
) -> None:
    openai_stub.handler = _reply_for_request
    runner = MatchRunner(_config(openai_stub), artifacts_root=tmp_path / "runs")

    result = runner.run()

    assert result.ticks == 120
    assert openai_stub.requests, "LLM 호출이 한 번도 없었다"

    # 조립 하드 검사: 전선에 나간 system+user 바이트를 직접 잰다.
    sent = [
        estimate_tokens(request["messages"][0]["content"])
        + estimate_tokens(request["messages"][1]["content"])
        for request in openai_stub.requests
    ]
    assert max(sent) <= PROMPT_CAP_TOKENS

    metrics = runner.metrics()
    budget = metrics["prompt_budget"]
    assert budget["cap_tokens"] == PROMPT_CAP_TOKENS
    assert budget["planned"] >= budget["executed"] > 0
    assert budget["skipped"] == 0
    assert budget["over_cap_rate"] == 0.0
    assert budget["trims"] == {}  # 상한 아래면 자르지 않는다
    assert budget["estimated_tokens"]["max"] <= PROMPT_CAP_TOKENS
    assert budget["estimated_tokens"]["samples"] == budget["planned"]
    # 고정 섹션은 제 상한을 지킨다(§7.1).
    assert budget["sections_max"]["system"] <= 750
    assert budget["sections_max"]["scenario"] <= 55
    assert budget["sections_max"]["ontology"] <= 165
    assert budget["sections_over_cap"] == {}

    store = runner.artifacts
    assert store is not None
    written = store.read_json("metrics.json")
    assert written["prompt_budget"]["estimated_tokens"]["max"] == budget["estimated_tokens"]["max"]


def test_trimmed_prompt_is_the_one_that_goes_out(tmp_path: Path, openai_stub: StubOpenAI) -> None:
    """상한을 조이면 하네스가 자른 payload가 그대로 나간다 — 어댑터가 다시 조립하지 않는다."""
    openai_stub.handler = _reply_for_request
    runner = MatchRunner(
        _config(openai_stub, time_limit_ticks=30, beachhead_ticks=15, prompt_cap_tokens=1600),
        artifacts_root=tmp_path / "runs",
    )

    runner.run()

    assert openai_stub.requests
    first = openai_stub.requests[0]
    payload = json.loads(first["messages"][1]["content"])
    # L1d가 유닛 표의 상수 열을 접었다 — 표는 `constant`를 들고 있고 열은 줄었다.
    assert "constant" in payload["own_units"]
    assert "posture" not in payload["own_units"]["fields"]
    budget = runner.metrics()["prompt_budget"]
    assert "L1d.unit_rows" in budget["trims"]
    assert budget["trim_rate"] > 0


def test_over_cap_skips_the_call_and_keeps_command_through_fallback(
    tmp_path: Path, openai_stub: StubOpenAI
) -> None:
    """L4 — 다 잘라도 넘으면 부르지 않는다. 단일 C2 좌석은 폴백으로 지휘를 잇는다."""
    openai_stub.handler = _reply_for_request
    runner = MatchRunner(
        _config(openai_stub, time_limit_ticks=60, beachhead_ticks=30, prompt_cap_tokens=300),
        artifacts_root=tmp_path / "runs",
    )

    result = runner.run()

    assert result.ticks == 60
    assert openai_stub.requests == []  # 상한을 넘긴 프롬프트는 전선에 나가지 않았다

    metrics = runner.metrics()
    assert metrics["decisions"].get("SKIPPED", 0) > 0
    budget = metrics["prompt_budget"]
    assert budget["skipped"] == budget["planned"] > 0
    assert budget["executed"] == 0
    assert budget["over_cap_rate"] == 1.0
    assert budget["estimated_tokens"]["max"] > 300
    # 건너뛴 호출은 폴백으로 이어졌고, 그 폴백은 모델 결정과 분리해 계상된다.
    assert metrics["fallback"]["by_reason"].get(OVER_CAP_REASON, 0) > 0
    assert metrics["llm"]["BLUE"]["calls"] == 0

    store = runner.artifacts
    assert store is not None
    decisions = store.read_orders()
    assert any(row["order"]["issuer"] == "SYSTEM" for row in decisions), "폴백 주문이 없다"


@pytest.mark.parametrize("cap", [0, PROMPT_CAP_TOKENS + 1])
def test_cap_above_the_contract_is_rejected(cap: int) -> None:
    """상한은 올릴 수 없다 — 2,200이 계약이고 설정은 낮추기만 한다(G-1·N-26)."""
    with pytest.raises(ValueError):
        MatchConfig(prompt_cap_tokens=cap)
