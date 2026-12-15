"""통합: 리플레이 웹 서버 — 메타·상태 스크러빙·이벤트·명령 로그·WS 재생 (SPEC §7.4, §9)."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from commandgrid.harness.artifacts import ArtifactStore
from commandgrid.harness.runner import MatchConfig, MatchRunner
from commandgrid.server.replay_app import create_replay_app

TICKS = 200


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> ArtifactStore:
    root = tmp_path_factory.mktemp("runs")
    config = MatchConfig(
        match_id="m-replay-app",
        seed=7,
        time_limit_ticks=TICKS,
        beachhead_ticks=100,
        pacing_ms=1,
        speed=0,
        record=True,
    )
    runner = MatchRunner(config, artifacts_root=root)
    runner.run()
    artifacts = runner.artifacts
    assert artifacts is not None
    return artifacts


@pytest.fixture(scope="module")
def client(store: ArtifactStore, tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    dist = tmp_path_factory.mktemp("dist")
    (dist / "index.html").write_text("<html><body>replay ui</body></html>", encoding="utf-8")
    app = create_replay_app(store, dist=dist)
    with TestClient(app) as test_client:
        yield test_client


def test_healthz_reports_replay_mode(client: TestClient) -> None:
    body = client.get("/healthz").json()
    assert body["status"] == "ok"
    assert body["mode"] == "replay"
    assert body["match_id"] == "m-replay-app"
    assert body["ticks"] == TICKS


def test_root_serves_the_same_web_client(client: TestClient) -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "replay ui" in response.text


def test_meta_describes_the_run(client: TestClient) -> None:
    body = client.get("/replay").json()
    assert body["match_id"] == "m-replay-app"
    assert body["ticks"] == TICKS
    assert body["scenario_id"] == "sc-east-coast-01"
    assert body["counts"]["orders"] > 0
    assert body["counts"]["events"] >= 0
    assert body["metrics"]["evidence_layer"] == "T0"
    assert body["speeds"][0] == 0.25 and body["speeds"][-1] == 8.0
    assert body["hashes"]["interval_ticks"] == 100

    verified = client.get("/replay", params={"verify": True}).json()
    assert verified["verification"]["ok"] is True


def test_map_is_served_for_the_replay(client: TestClient) -> None:
    payload = client.get("/replay/map").json()
    assert payload["match_id"] == "m-replay-app"
    assert len(payload["terrain"]["cells"]) == 640


def test_state_can_be_scrubbed_to_any_tick(client: TestClient) -> None:
    first = client.get("/replay/state", params={"tick": 0}).json()
    later = client.get("/replay/state", params={"tick": 150}).json()
    assert first["tick"] == 0
    assert later["tick"] == 150
    assert later["units"], "units must be present at a mid-match tick"
    assert later["objectives"]

    fog = client.get("/replay/state", params={"tick": 150, "side": "BLUE", "view": "fog"}).json()
    assert {row["side"] for row in fog["units"]} == {"BLUE"}

    clamped = client.get("/replay/state", params={"tick": 10**6}).json()
    assert clamped["tick"] == TICKS


def test_events_and_order_log_are_windowed(client: TestClient) -> None:
    events = client.get("/replay/events", params={"from_tick": 0, "to_tick": TICKS}).json()
    assert events["count"] == len(events["events"])
    assert all(0 <= row["tick"] <= TICKS for row in events["events"])

    orders = client.get("/replay/orders", params={"from_tick": 0, "to_tick": TICKS}).json()
    assert orders["orders"]
    row = orders["orders"][0]
    assert {"tick", "status", "order"} <= set(row)
    assert row["order"]["kind"]

    accepted = client.get(
        "/replay/orders", params={"from_tick": 0, "to_tick": TICKS, "status": "ACCEPT"}
    ).json()
    assert all(item["status"] == "ACCEPT" for item in accepted["orders"])
    empty = client.get("/replay/events", params={"from_tick": TICKS + 50}).json()
    assert empty["events"] == []


def test_stream_replays_from_a_tick(client: TestClient) -> None:
    with client.websocket_connect("/replay/stream?from_tick=150&speed=8") as socket:
        first = socket.receive_json()
        assert first["type"] == "state"
        assert first["tick"] == 150
        ticks: list[int] = []
        kinds: set[str] = set()
        for _ in range(120):
            message: dict[str, Any] = socket.receive_json()
            kinds.add(message["type"])
            if message["type"] in ("state", "delta"):
                ticks.append(int(message["tick"]))
            if message["type"] == "replay_end":
                break
        assert "delta" in kinds
        assert ticks == sorted(ticks), "ticks must advance"
        assert ticks[-1] >= 150
