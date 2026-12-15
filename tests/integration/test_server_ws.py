"""통합: WebSocket 스트림 — 초기 상태·델타·이벤트·종료 시 마지막 상태 (SPEC §7.3)."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from commandgrid.server.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(runs_root=tmp_path / "runs")
    with TestClient(app) as test_client:
        yield test_client


def _create(client: TestClient, **overrides: Any) -> str:
    body: dict[str, Any] = {
        "seed": 7,
        "time_limit_ticks": 300,
        "beachhead_ticks": 100,
        "pacing_ms": 1,
        "record": False,
        "auto_start": False,
    }
    body.update(overrides)
    response = client.post("/matches", json=body)
    assert response.status_code == 201, response.text
    match_id: str = response.json()["match_id"]
    return match_id


def _wait(
    client: TestClient,
    match_id: str,
    predicate: Callable[[dict[str, Any]], bool],
    *,
    timeout: float = 10.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        summary = client.get(f"/matches/{match_id}").json()
        if predicate(summary):
            return summary
        time.sleep(0.01)
    raise AssertionError(f"condition not met for {match_id}")


def test_stream_opens_with_state_and_then_deltas(client: TestClient) -> None:
    match_id = _create(client)
    with client.websocket_connect(f"/matches/{match_id}/stream?side=BLUE") as socket:
        first = socket.receive_json()
        assert first["type"] == "state"
        assert first["tick"] == 0
        assert first["units"] and first["supply"]

        client.post(f"/matches/{match_id}/start")
        kinds: set[str] = set()
        for _ in range(30):
            message = socket.receive_json()
            kinds.add(message["type"])
            if {"delta", "state"} <= kinds:
                break
        assert "delta" in kinds
        assert "state" in kinds


def test_stream_alias_path_works(client: TestClient) -> None:
    match_id = _create(client)
    with client.websocket_connect(f"/matches/{match_id}/ws") as socket:
        assert socket.receive_json()["type"] == "state"


def test_stream_sends_final_state_for_finished_match(client: TestClient) -> None:
    match_id = _create(client, time_limit_ticks=150)
    client.post(f"/matches/{match_id}/start")
    final = _wait(client, match_id, lambda summary: summary["status"] == "finished")
    with client.websocket_connect(f"/matches/{match_id}/stream") as socket:
        state = socket.receive_json()
        assert state["type"] == "state"
        assert state["tick"] == final["tick"]
        assert state["phase"] == "ENDED"


def test_stream_rejects_unknown_match(client: TestClient) -> None:
    with (
        pytest.raises(WebSocketDisconnect),
        client.websocket_connect("/matches/m-missing/stream") as socket,
    ):
        socket.receive_json()
