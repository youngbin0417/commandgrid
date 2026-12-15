"""통합: 웹 UI 서빙·지도·기본값 — `/`·`/config`·`/map` (SPEC §7.1, §9)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from commandgrid.server.app import create_app


def _fake_dist(tmp_path: Path) -> Path:
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text(
        '<!doctype html><html><body><div id="app">CommandGrid UI</div>'
        '<script type="module" src="./assets/app.js"></script></body></html>',
        encoding="utf-8",
    )
    (dist / "assets" / "app.js").write_text("console.log('cg');\n", encoding="utf-8")
    return dist


@pytest.fixture
def client_with_web(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(runs_root=tmp_path / "runs", web_dist=_fake_dist(tmp_path))
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client_without_web(tmp_path: Path) -> Iterator[TestClient]:
    app = create_app(runs_root=tmp_path / "runs", web_dist=tmp_path / "missing-dist")
    with TestClient(app) as test_client:
        yield test_client


def test_root_serves_built_ui(client_with_web: TestClient) -> None:
    response = client_with_web.get("/")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "CommandGrid UI" in response.text
    asset = client_with_web.get("/assets/app.js")
    assert asset.status_code == 200
    assert "console.log" in asset.text
    assert client_with_web.get("/healthz").json()["web_ui"] is True


def test_root_without_build_explains_how_to_build(client_without_web: TestClient) -> None:
    response = client_without_web.get("/")
    assert response.status_code == 200
    assert "빌드" in response.text
    assert client_without_web.get("/healthz").json()["web_ui"] is False


def test_config_endpoint_offers_defaults(client_with_web: TestClient) -> None:
    body = client_with_web.get("/config").json()
    # 두 번째 시나리오가 등록되면서 웹 선택지가 늘었다 — 기본값은 그대로다(§2.7).
    assert body["scenarios"] == ["sc-east-coast-01", "sc-ridge-defense-01"]
    assert body["defaults"]["scenario"] == "sc-east-coast-01"
    assert body["defaults"]["seed"] == 7
    assert body["defaults"]["time_limit_ticks"] == 27_000
    assert body["speed_range"]["max"] == 8.0


def _create(client: TestClient) -> str:
    body: dict[str, Any] = {
        "seed": 7,
        "time_limit_ticks": 400,
        "beachhead_ticks": 100,
        "pacing_ms": 1,
        "record": False,
        "auto_start": False,
    }
    response = client.post("/matches", json=body)
    assert response.status_code == 201, response.text
    match_id: str = response.json()["match_id"]
    return match_id


def test_map_endpoint_serves_terrain_and_objectives(client_with_web: TestClient) -> None:
    match_id = _create(client_with_web)
    payload = client_with_web.get(f"/matches/{match_id}/map").json()
    assert payload["match_id"] == match_id
    assert payload["grid"]["width"] == 32
    assert len(payload["terrain"]["cells"]) == 640
    assert [objective["label"] for objective in payload["objectives"]] == ["A", "B"]
    assert payload["supply"][0]["segments"]


def test_state_view_switch(client_with_web: TestClient) -> None:
    match_id = _create(client_with_web)
    spectator = client_with_web.get(
        f"/matches/{match_id}/state", params={"side": "BLUE", "view": "spectator"}
    ).json()
    fog = client_with_web.get(
        f"/matches/{match_id}/state", params={"side": "BLUE", "view": "fog"}
    ).json()
    assert {row["side"] for row in spectator["units"]} == {"BLUE", "RED"}
    assert {row["side"] for row in fog["units"]} == {"BLUE"}
    assert spectator["view"] == "spectator" and fog["view"] == "fog"
