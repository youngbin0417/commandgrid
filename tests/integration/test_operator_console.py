"""통합: 오퍼레이터 콘솔 — 승인 큐 상호작용 E2E·`fog` 격리·감사 추적 (설계 §4.5·§4.8, P4-9).

주장은 다섯이다.

1. **매치를 띄우면 고영향 COA가 보류되고 콘솔 블록이 상태에 실린다** — `POST /matches`(A-2) →
   틱 전진 → `state.coa`·`state.approval`·`state.moe`·`GET /decisions`.
2. **승인·기각·수정이 실제로 큐를 움직인다** — `POST /matches/{id}/approval` 뒤 WS 상태의 큐가
   줄고, 승인된 항은 **잠그지 않고** 엔진에 닿는다(`orders.jsonl` `source="approval"`).
3. **감사가 남는다** — `operator.jsonl`의 `held`·`approved`·`modified`·`rejected` 행과
   `reject_reason`이 1:1로 남고 `verify_approval`이 통과한다.
4. **`fog` 뷰는 상대를 보여 주지 않는다** — WS·REST 어느 쪽으로 받아도 콘솔 블록에 `RED`가 없다.
5. **리플레이에서도 콘솔이 깨지지 않는다** — `GET /replay/state`가 같은 블록을 돌려준다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from commandgrid.harness.approval import verify_approval
from commandgrid.harness.artifacts import ArtifactStore
from commandgrid.server.app import MatchRuntime, create_app
from commandgrid.server.replay_app import create_replay_app

ZONE = (9, 7)


def _runtime(client: TestClient, match_id: str) -> MatchRuntime:
    app_instance = client.app
    return app_instance.state.registry.get(match_id)  # type: ignore[no-any-return]


def _create(client: TestClient, match_id: str, *, policy: str = "A-2") -> str:
    response = client.post(
        "/matches",
        json={
            "match_id": match_id,
            "seed": 7,
            "time_limit_ticks": 1200,
            "beachhead_ticks": 100,
            "auto_start": False,
            "speed": 0,
            "record": True,
            "approval": {
                "enabled": True,
                "policy": policy,
                "timeout_ticks": 60,
                "restricted_zones": [list(ZONE)],
            },
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["match_id"])


def _step_until_held(runtime: MatchRuntime, *, limit: int = 400) -> dict[str, Any]:
    """보류 항이 생길 때까지 전진한다 — A-2는 소티·재밍·제한 구역 화력을 붙잡는다."""
    for _ in range(limit):
        runtime.step()
        state = runtime.runner.approval_state("BLUE")
        if state["queue"]:
            return state
    raise AssertionError("A-2 판에서 보류 항이 생기지 않았다")


def _blocks(message: dict[str, Any]) -> dict[str, Any]:
    return {key: message[key] for key in ("coa", "approval", "moe")}


def _newest_held(state: dict[str, Any], *, exclude: set[str]) -> list[dict[str, Any]]:
    """가장 최근 COA의 보류 항 묶음 — 같은 COA는 함께 종결된다."""
    for item in reversed(state["queue"]):
        coa_id = str(item["coa_id"])
        if coa_id in exclude:
            continue
        group = [row for row in state["queue"] if row["coa_id"] == coa_id]
        if len(group) >= 1:
            return group
    raise AssertionError("새 보류 COA가 없다")


# ---------- 1. 상태에 콘솔 블록이 실린다 ----------


def test_console_blocks_ride_the_state_and_the_decisions_endpoint(tmp_path: Path) -> None:
    app_instance = create_app(runs_root=tmp_path)
    client = TestClient(app_instance)
    match_id = _create(client, "m-p4-9-blocks")
    runtime = _runtime(client, match_id)
    state = _step_until_held(runtime)

    wire = client.get(f"/matches/{match_id}/state").json()
    blocks = _blocks(wire)
    assert blocks["coa"]["sides"]["BLUE"]["coa_id"] == state["queue"][0]["coa_id"]
    assert blocks["approval"]["policy"] == "A-2"
    assert blocks["approval"]["pending"] >= len(state["queue"])
    assert blocks["approval"]["restricted_zones"] == [list(ZONE)]
    assert "sortie_commit" in blocks["approval"]["triggers"]
    assert (
        blocks["approval"]["queue"][0]["expires_tick"] > blocks["approval"]["queue"][0]["held_tick"]
    )
    moe = blocks["moe"]["sides"]["BLUE"]
    assert moe["source"]["comms_uptime_milli"] is not None  # 표본이 쌓였다
    assert moe["readiness"] is not None
    assert blocks["moe"]["judge"]["scenario_id"] == "sc-east-coast-01"

    coa = client.get(f"/matches/{match_id}/coa", params={"side": "BLUE"}).json()
    assert coa["queue"][0]["coa_id"] == blocks["coa"]["sides"]["BLUE"]["coa_id"]

    decisions = client.get(f"/matches/{match_id}/decisions", params={"side": "BLUE"}).json()
    assert decisions["rows"]
    held_rows = [row for row in decisions["rows"] if row["approval_held"]]
    assert held_rows, "라우팅 행이 보류를 세지 않았다"
    assert all(row["credit_milli"] is None for row in decisions["rows"])

    with client.websocket_connect(f"/matches/{match_id}/stream?side=BLUE&view=spectator") as sock:
        first = sock.receive_json()
    assert first["type"] == "state"
    assert set(_blocks(first)) == {"coa", "approval", "moe"}
    assert first["approval"]["pending"] >= len(state["queue"])


# ---------- 2·3. 승인·기각·수정 E2E ----------


def test_approval_queue_approve_reject_modify_end_to_end(tmp_path: Path) -> None:
    app_instance = create_app(runs_root=tmp_path)
    client = TestClient(app_instance)
    match_id = _create(client, "m-p4-9-approval")
    runtime = _runtime(client, match_id)
    state = _step_until_held(runtime)

    approved_group = _newest_held(state, exclude=set())
    approve_id = str(approved_group[0]["coa_id"])
    ack = client.post(
        f"/matches/{match_id}/approval",
        json={"side": "BLUE", "coa_id": approve_id, "action": "approve"},
    )
    assert ack.status_code == 200, ack.text
    assert ack.json()["resolved"] == len(approved_group) == ack.json()["resolved"]

    # 승인은 부대 잠금이 아니다(H-2) — 오퍼레이터는 조종을 인수하지 않았다.
    runtime.step()
    assert runtime.runner.world.human_locks == ()

    # 기각 — 사유 코드가 감사 행에 남는다.
    state = _step_until_held(runtime)
    reject_group = _newest_held(state, exclude={approve_id})
    reject_id = str(reject_group[0]["coa_id"])
    rejected = client.post(
        f"/matches/{match_id}/approval",
        json={
            "side": "BLUE",
            "coa_id": reject_id,
            "action": "reject",
            "reject_reason": "roe_violation",
        },
    )
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["action"] == "reject"

    # 수정(부분 승인) — 지정한 항만 승인한다.
    state = _step_until_held(runtime)
    exclude = {approve_id, reject_id}
    modify_group = _newest_held(state, exclude=exclude)
    modify_id = str(modify_group[0]["coa_id"])
    modified = client.post(
        f"/matches/{match_id}/approval",
        json={
            "side": "BLUE",
            "coa_id": modify_id,
            "action": "modify",
            "indexes": [int(modify_group[0]["action_index"])],
        },
    )
    assert modified.status_code == 200, modified.text
    assert modified.json()["resolved"] == 1

    # 이미 종결된 COA는 다시 풀 수 없다.
    again = client.post(
        f"/matches/{match_id}/approval",
        json={"side": "BLUE", "coa_id": approve_id, "action": "approve"},
    )
    assert again.status_code == 404

    # WS 상태가 실제로 달라졌다 — 큐에서 빠지고 승인 수치가 올라간다.
    with client.websocket_connect(f"/matches/{match_id}/stream?side=BLUE&view=fog") as sock:
        wire = sock.receive_json()
    queue_ids = {str(item["coa_id"]) for item in wire["approval"]["queue"]}
    assert approve_id not in queue_ids
    assert reject_id not in queue_ids
    summary = wire["approval"]["side_summary"]
    assert summary["approved"] + summary["modified"] >= 1
    assert summary["rejected"] >= 1
    assert summary["reject_reasons"] == {"roe_violation": 1}

    runtime.runner.finish()
    store = runtime.runner.artifacts
    assert store is not None
    operator = store.read_operator()
    events = [row["event"] for row in operator]
    assert events.count("held") >= 3
    assert "approved" in events and "modified" in events and "rejected" in events
    rejected_rows = [row for row in operator if row["event"] == "rejected"]
    assert all(row["reject_reason"] == "roe_violation" for row in rejected_rows)
    assert all(row["source"] == "operator" for row in rejected_rows)
    approved_orders = [row for row in store.read_orders() if row["source"] == "approval"]
    assert approved_orders, "승인된 항이 엔진에 닿지 않았다"
    assert all(row["status"] == "ACCEPT" for row in approved_orders)
    verification = verify_approval(store)
    assert verification.ok, verification.as_dict()


def test_approval_without_a_reason_is_rejected_by_the_contract(tmp_path: Path) -> None:
    app_instance = create_app(runs_root=tmp_path)
    client = TestClient(app_instance)
    match_id = _create(client, "m-p4-9-bad-reason")
    runtime = _runtime(client, match_id)
    state = _step_until_held(runtime)
    coa_id = str(state["queue"][0]["coa_id"])
    response = client.post(
        f"/matches/{match_id}/approval",
        json={"side": "BLUE", "coa_id": coa_id, "action": "reject", "reject_reason": "vibes"},
    )
    assert response.status_code == 422  # 사유 코드 6종 밖


# ---------- 4. fog 격리 ----------


def test_fog_view_never_carries_the_other_side(tmp_path: Path) -> None:
    app_instance = create_app(runs_root=tmp_path)
    client = TestClient(app_instance)
    match_id = _create(client, "m-p4-9-fog")
    runtime = _runtime(client, match_id)
    _step_until_held(runtime)

    fog = client.get(f"/matches/{match_id}/state", params={"view": "fog", "side": "BLUE"}).json()
    assert "RED" not in json.dumps(_blocks(fog), ensure_ascii=False)
    assert list(fog["coa"]["sides"]) == ["BLUE"]
    assert list(fog["moe"]["sides"]) == ["BLUE"]
    assert {item["side"] for item in fog["approval"]["queue"]} == {"BLUE"}
    assert "summary" not in fog["approval"]
    assert all("RED" not in point for point in fog["moe"]["series"])

    spectator = client.get(f"/matches/{match_id}/state").json()
    assert set(spectator["coa"]["sides"]) == {"BLUE", "RED"}
    assert set(spectator["moe"]["sides"]) == {"BLUE", "RED"}

    with client.websocket_connect(f"/matches/{match_id}/stream?side=BLUE&view=fog") as sock:
        wire = sock.receive_json()
    assert "RED" not in json.dumps(_blocks(wire), ensure_ascii=False)
    # 부대·잠금도 같은 규칙이다(기존 계약 그대로).
    assert {unit["side"] for unit in wire["units"]} == {"BLUE"}


# ---------- 5. 리플레이 ----------


def test_replay_console_blocks_stay_consistent(tmp_path: Path) -> None:
    app_instance = create_app(runs_root=tmp_path)
    client = TestClient(app_instance)
    match_id = _create(client, "m-p4-9-replay")
    runtime = _runtime(client, match_id)
    _step_until_held(runtime)
    runtime.runner.finish()

    store = ArtifactStore(tmp_path, match_id)
    replay_client = TestClient(create_replay_app(store))
    for tick in (0, runtime.runner.world.tick):
        payload = replay_client.get(
            "/replay/state", params={"tick": tick, "side": "BLUE", "view": "fog"}
        ).json()
        assert set(_blocks(payload)) == {"coa", "approval", "moe"}
        assert list(payload["moe"]["sides"]) == ["BLUE"]
        assert payload["approval"]["read_only"] is True
        assert payload["approval"]["policy"] == "A-2"
        assert "RED" not in json.dumps(_blocks(payload), ensure_ascii=False)
    meta = replay_client.get("/replay").json()
    assert meta["ticks"] == runtime.runner.world.tick
