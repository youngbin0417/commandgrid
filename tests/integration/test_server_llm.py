"""통합: 서버 API에서 어댑터를 골라 LLM 매치를 만든다 — `POST /matches` + 스텁 모델 ([T0]).

`blue_agent` 같은 선택자 하나로 웹/CLI/API가 같은 하네스를 쓴다는 것을 확인한다. 성능 수치는 아니다.
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from commandgrid.server.app import create_app
from conftest import StubOpenAI, chat_completion


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    with TestClient(create_app(runs_root=tmp_path / "runs")) as test_client:
        yield test_client


def _reply_for_request(request: dict[str, Any]) -> dict[str, Any]:
    payload = json.loads(request["messages"][1]["content"])
    units = payload.get("own_units") or []
    if payload.get("role") != "BATTALION" or not units:
        return chat_completion('{"orders": []}')
    unit_id = units[0]["unit_id"]
    return chat_completion(
        json.dumps({"orders": [{"kind": "move", "unit_id": unit_id, "to": {"x": 10, "y": 8}}]})
    )


def test_api_creates_match_with_llm_selector(client: TestClient, openai_stub: StubOpenAI) -> None:
    openai_stub.handler = _reply_for_request
    response = client.post(
        "/matches",
        json={
            "seed": 7,
            "time_limit_ticks": 100,
            "beachhead_ticks": 50,
            "speed": 1.0,
            "pacing_ms": 10,
            "record": False,
            "auto_start": True,
            "blue_agent": f"stub:my-model@{openai_stub.url}",
        },
    )
    assert response.status_code == 201, response.text
    match_id = response.json()["match_id"]

    deadline = time.monotonic() + 20.0
    summary = client.get(f"/matches/{match_id}").json()
    while time.monotonic() < deadline and summary["status"] not in ("finished", "stopped"):
        time.sleep(0.02)
        summary = client.get(f"/matches/{match_id}").json()

    assert summary["status"] == "finished"
    assert summary["tick"] == 100
    metrics = client.get(f"/matches/{match_id}/metrics").json()
    assert openai_stub.requests, "LLM 호출이 없었다"
    assert metrics["llm"]["BLUE"]["calls"] > 0
    assert metrics["llm"]["BLUE"]["tokens_in"] > 0
    assert metrics["orders"]["accepted"] > 0
    assert metrics["order_validity"] >= 0.9
