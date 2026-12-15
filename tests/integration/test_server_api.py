"""통합: FastAPI REST — 수명주기·인간 명령·스냅샷·아티팩트 (SPEC §7.3)."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from commandgrid.server.app import create_app


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(runs_root=tmp_path / "runs")
    with TestClient(app) as test_client:
        yield test_client


def _create(client: TestClient, **overrides: Any) -> str:
    body: dict[str, Any] = {
        "seed": 7,
        "time_limit_ticks": 400,
        "beachhead_ticks": 100,
        "pacing_ms": 1,
        "record": True,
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
    summary = client.get(f"/matches/{match_id}").json()
    while time.monotonic() < deadline:
        summary = client.get(f"/matches/{match_id}").json()
        if predicate(summary):
            return summary
        time.sleep(0.01)
    raise AssertionError(f"condition not met: {summary}")


def test_healthz_reports_protocol(client: TestClient) -> None:
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["protocol_version"] == 1


def test_match_lifecycle_start_pause_speed_stop(client: TestClient) -> None:
    match_id = _create(client)
    created = client.get(f"/matches/{match_id}").json()
    assert created["status"] == "created"
    assert created["tick"] == 0

    assert client.post(f"/matches/{match_id}/start").json()["status"] == "running"
    running = _wait(client, match_id, lambda summary: summary["tick"] >= 20)
    assert running["phase"] in ("H_HOUR", "INLAND")

    assert client.post(f"/matches/{match_id}/pause").json()["status"] == "paused"
    frozen_tick = client.get(f"/matches/{match_id}").json()["tick"]
    time.sleep(0.1)
    assert client.get(f"/matches/{match_id}").json()["tick"] == frozen_tick

    assert client.post(f"/matches/{match_id}/speed", json={"speed": 4}).json()["speed"] == 4
    assert client.post(f"/matches/{match_id}/start").json()["status"] == "running"
    resumed = _wait(client, match_id, lambda summary: summary["tick"] > frozen_tick)
    assert resumed["tick"] > frozen_tick

    stopped = client.post(f"/matches/{match_id}/stop").json()
    assert stopped["status"] in ("stopped", "finished")


def test_match_runs_to_time_limit_and_reports_result(client: TestClient) -> None:
    match_id = _create(client)
    client.post(f"/matches/{match_id}/start")
    final = _wait(client, match_id, lambda summary: summary["status"] == "finished")
    assert final["tick"] == 400
    assert final["phase"] == "ENDED"
    assert final["winner"] in ("BLUE", "RED", None)
    assert final["state_hash"]


def test_stopping_a_created_match_marks_it_stopped(client: TestClient) -> None:
    match_id = _create(client)
    stopped = client.post(f"/matches/{match_id}/stop").json()
    assert stopped["status"] == "stopped"
    assert stopped["phase"] != "ENDED"
    assert client.get(f"/matches/{match_id}/artifacts/result.json").json()["stopped"] is True


def test_speed_validation_and_unknown_match(client: TestClient) -> None:
    match_id = _create(client)
    assert client.post(f"/matches/{match_id}/speed", json={"speed": 99}).status_code == 422
    assert client.get("/matches/m-does-not-exist").status_code == 404


def test_human_order_and_override(client: TestClient) -> None:
    match_id = _create(client)
    for _ in range(3):
        client.post(f"/matches/{match_id}/start")
        client.post(f"/matches/{match_id}/pause")

    accepted = client.post(
        f"/matches/{match_id}/orders",
        json={
            "side": "BLUE",
            "order": {"kind": "move", "unit_id": "BLU-INF-101", "to": {"x": 6, "y": 8}},
        },
    ).json()
    assert accepted["status"] == "ACCEPT"
    assert accepted["deliver_ticks"] >= 1
    assert accepted["order_id"].startswith("ord-")

    snapshot = client.get(
        f"/matches/{match_id}/snapshot", params={"side": "BLUE", "role": "BATTALION"}
    ).json()
    assert "BLU-INF-101" in snapshot["human_controlled"]

    claimed = client.post(
        f"/matches/{match_id}/override",
        json={"side": "BLUE", "unit_id": "BLU-ARM-101"},
    ).json()
    assert claimed["until_tick"] > claimed["since_tick"]
    released = client.post(
        f"/matches/{match_id}/override",
        json={"side": "BLUE", "unit_id": "BLU-ARM-101", "action": "RELEASE"},
    ).json()
    assert released["released"] is True

    rejected = client.post(
        f"/matches/{match_id}/orders",
        json={
            "side": "BLUE",
            "order": {"kind": "move", "unit_id": "BLU-INF-999", "to": {"x": 6, "y": 8}},
        },
    ).json()
    assert rejected["status"] == "REJECT"
    assert rejected["reason"] == "UNKNOWN_UNIT"

    assert (
        client.post(
            f"/matches/{match_id}/override", json={"side": "RED", "unit_id": "BLU-ARM-101"}
        ).status_code
        == 404
    )


def test_snapshot_and_state_payloads(client: TestClient) -> None:
    match_id = _create(client)
    snapshot = client.get(
        f"/matches/{match_id}/snapshot", params={"side": "RED", "role": "COMMANDER"}
    ).json()
    assert snapshot["side"] == "RED"
    assert snapshot["role"] == "COMMANDER"
    assert snapshot["own_units"] and snapshot["objectives"]
    # 기본 좌석은 단일 C2다(N-27): 전구를 보고 11종·12개까지 낸다(설계 §4.1).
    assert snapshot["formation_id"] is None
    assert len(snapshot["allowed_orders"]) == 11
    assert snapshot["max_orders"] == 12
    assert snapshot["valid_until_tick"] == snapshot["tick"] + 20

    state = client.get(f"/matches/{match_id}/state", params={"side": "BLUE"}).json()
    assert state["type"] == "state"
    assert {unit["side"] for unit in state["units"]} == {"BLUE", "RED"}
    assert state["supply"][0]["route_id"].startswith("msr-")


def test_metrics_and_artifacts_after_finish(client: TestClient) -> None:
    match_id = _create(client)
    client.post(f"/matches/{match_id}/start")
    _wait(client, match_id, lambda summary: summary["status"] == "finished")

    metrics = client.get(f"/matches/{match_id}/metrics").json()
    assert metrics["evidence_layer"] == "T0"
    assert 0.0 <= metrics["order_validity"] <= 1.0
    assert metrics["budget"][0]["side"] == "BLUE"

    listing = client.get(f"/matches/{match_id}/artifacts").json()
    names = [row["name"] for row in listing["artifacts"]]
    assert "manifest.json" in names and "replay/hashes.json" in names
    assert client.get(f"/matches/{match_id}/artifacts/report.md").status_code == 200
    assert client.get(f"/matches/{match_id}/artifacts/nope.md").status_code == 404

    replay = client.get(f"/matches/{match_id}/replay", params={"verify": True}).json()
    assert replay["counts"]["orders"] > 0
    assert replay["verification"]["ok"] is True


def test_orders_after_end_return_conflict(client: TestClient) -> None:
    match_id = _create(client, time_limit_ticks=120)
    client.post(f"/matches/{match_id}/start")
    _wait(client, match_id, lambda summary: summary["status"] == "finished")
    response = client.post(
        f"/matches/{match_id}/orders",
        json={"side": "BLUE", "order": {"kind": "hold", "unit_id": "BLU-INF-101"}},
    )
    assert response.status_code == 409


def test_recording_can_be_disabled(client: TestClient) -> None:
    match_id = _create(client, record=False, time_limit_ticks=120)
    assert client.get(f"/matches/{match_id}/artifacts").status_code == 404
    assert client.get(f"/matches/{match_id}/replay").status_code == 404


def test_two_matches_same_seed_reach_same_hash(tmp_path: Path) -> None:
    """상태 해시는 `match_id`를 포함한다 — 같은 id·시드면 같은 해시여야 한다(N-9)."""
    app_one = create_app(runs_root=tmp_path / "a")
    app_two = create_app(runs_root=tmp_path / "b")
    hashes: list[str] = []
    for app in (app_one, app_two):
        with TestClient(app) as client:
            match_id = _create(client, record=False, time_limit_ticks=300, match_id="m-fixed-seed7")
            client.post(f"/matches/{match_id}/start")
            final = _wait(client, match_id, lambda summary: summary["status"] == "finished")
            hashes.append(final["state_hash"])
    assert hashes[0] == hashes[1]


def test_config_advertises_agent_selectors(client: TestClient) -> None:
    """선택자는 제공자 이름이 아니라 `llm[:MODEL][@BASE_URL]` 하나다(D-4)."""
    payload = client.get("/config").json()
    agents = payload["agents"]
    assert agents["adapters"] == ["rulebot", "llm"]
    assert agents["selectors"] == ["rulebot", "llm", "llm:MODEL", "llm:MODEL@BASE_URL"]
    assert set(agents["env_names"]) == {"base_url", "api_key", "model"}
    assert agents["env_names"]["base_url"][0] == "CG_BLUE_LLM_BASE_URL"
    assert "CG_LLM_API_KEY" in agents["env_names"]["api_key"]
    # 채워졌는지만 알리고 키 값은 절대 내보내지 않는다(N-13).
    assert set(agents["ready"]) == {"BLUE", "RED"}
    assert all(isinstance(value, bool) for value in agents["ready"].values())

    body = json.dumps(agents)
    assert "http://" not in body and "sk-" not in body
    for name in ("CG_LLM_BASE_URL",):
        value = os.environ.get(name)
        if value:
            assert value not in body


def test_create_match_with_bad_agent_selector_is_400(client: TestClient) -> None:
    response = client.post("/matches", json={"blue_agent": "not-a-real-selector"})
    assert response.status_code == 400
    assert "selector" in response.text


def test_create_match_with_unconfigured_llm_is_400(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in (
        "CG_LLM_API_KEY",
        "CG_BLUE_LLM_API_KEY",
        "CG_BLUE_LLM_BASE_URL",
        "CG_LLM_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)
    response = client.post(
        "/matches",
        json={"blue_agent": "llm:some-model", "auto_start": False, "record": False},
    )
    assert response.status_code == 400
    assert "CG_LLM_API_KEY" in response.text  # 어떤 환경변수가 비었는지 알려 준다
