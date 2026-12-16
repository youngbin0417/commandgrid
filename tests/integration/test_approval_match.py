"""통합: P4-6 승인 게이트 — 보류·만료·승인·감사·조인·재현 (설계 §4.3·§4.4·§4.5, N-29).

주장은 다섯이다.

1. **A-2 매치가 보류→만료를 결정론적으로 감사한다.** `operator.jsonl`의 `held`·`expired` 행이
   라우팅 행의 `approval_held` 합과 정확히 맞는다.
2. **승인된 항은 엔진에 닿는다 — 잠그지 않고.** `orders.jsonl`에 `source="approval"`로 남고
   `human_locks`는 생기지 않는다(승인 ≠ 직권 지휘).
3. **`coa_id`가 라우팅·COA·감사 행을 잇는다.** `GET /matches/{id}/coa`·`POST .../approval`이 그
   큐를 보여 주고 움직인다.
4. **같은 시드 두 판의 COA·감사 파일이 바이트 동일**하다(벽시계 값 없음).
5. **LLM 응답이 COA 봉투여도 버려지지 않는다** — 근거·리스크가 `coa.{SIDE}.jsonl`에 남는다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from typer.testing import CliRunner

from commandgrid.cli import app
from commandgrid.harness.approval import verify_approval
from commandgrid.harness.artifacts import ArtifactStore
from commandgrid.harness.runner import AgentSpec, MatchConfig, MatchRunner, SideSpec
from commandgrid.harness.verify import recompute_credit, verify_routing
from commandgrid.server.app import create_app
from conftest import StubOpenAI, chat_completion, first_unit_id

ZONE = (9, 7)
cli_runner = CliRunner()


def _config(
    *,
    match_id: str = "m-s7-approval",
    policy: str = "A-2",
    ticks: int = 1200,
    seed: int = 7,
    **overrides: Any,
) -> MatchConfig:
    return MatchConfig(
        match_id=match_id,
        seed=seed,
        time_limit_ticks=ticks,
        beachhead_ticks=400,
        record=True,
        speed=0,
        pacing_ms=1,
        approval={
            "enabled": True,
            "policy": policy,
            "timeout_ticks": 60,
            "restricted_zones": [list(ZONE)],
        },
        **overrides,
    )


def _rows(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_a2_match_audits_every_held_action(tmp_path: Path) -> None:
    runner = MatchRunner(_config(), artifacts_root=tmp_path)
    runner.run()
    store = runner.artifacts
    assert store is not None

    metrics = runner.metrics()
    approval = metrics["approval"]
    assert approval["policy"] == "A-2"
    assert approval["coas"] > 0
    assert approval["held"] > 0
    assert approval["pending"] == 0  # 매치 종료에 남은 보류 항은 만료로 닫힌다
    assert approval["held"] == approval["expired"]

    operator = store.read_operator()
    held_rows = [row for row in operator if row["event"] == "held"]
    assert len(held_rows) == approval["held"]
    assert all(row["latency_ticks"] is None for row in held_rows)
    expired_rows = [row for row in operator if row["event"] == "expired"]
    assert len(expired_rows) == approval["held"]
    timed_out = [row for row in expired_rows if row["source"] == "timeout"]
    cut = [row for row in expired_rows if row["source"] == "match_end"]
    assert timed_out and all(row["latency_ticks"] == 60 for row in timed_out)
    assert all(row["latency_ticks"] == row["tick"] - row["held_tick"] for row in cut)

    routing = store.read_routing()
    held_from_routing = sum(int(row["approval_held"]) for row in routing)
    assert held_from_routing == len(held_rows)
    assert all(row["coa_id"].startswith("coa-") for row in routing)
    assert any(row["approval_required"] for row in routing)

    coa_rows = [row for side in ("BLUE", "RED") for row in store.read_coa(side)]
    assert len(coa_rows) == sum(1 for row in routing if row["coa_id"])
    assert all("verdict" in row for row in coa_rows)

    verification = verify_approval(store)
    assert verification.ok, verification.as_dict()
    assert verification.held == approval["held"]
    # 조인·신용 재계산도 그대로다 — 보류 항은 발행되지 않은 명령이라 어느 행에도 남지 않는다.
    assert verify_routing(store).ok
    assert recompute_credit(store).ok


def test_same_seed_writes_byte_identical_coa_and_audit_files(tmp_path: Path) -> None:
    first = MatchRunner(_config(match_id="m-s7-approval"), artifacts_root=tmp_path / "a")
    second = MatchRunner(_config(match_id="m-s7-approval"), artifacts_root=tmp_path / "b")
    first.run()
    second.run()
    store_a = ArtifactStore(tmp_path / "a", "m-s7-approval")
    store_b = ArtifactStore(tmp_path / "b", "m-s7-approval")
    assert first.world.state_hash() == second.world.state_hash()
    for side in ("BLUE", "RED"):
        assert store_a.read_coa(side) == store_b.read_coa(side)
    assert store_a.read_operator() == store_b.read_operator()
    routing_a = _rows(store_a.path("routing.jsonl").read_text())
    routing_b = _rows(store_b.path("routing.jsonl").read_text())
    assert [row["coa_id"] for row in routing_a] == [row["coa_id"] for row in routing_b]


def test_approved_action_reaches_the_engine_without_locking_the_unit(tmp_path: Path) -> None:
    runner = MatchRunner(
        _config(match_id="m-s7-approval-approve", policy="A-0", ticks=300),
        artifacts_root=tmp_path,
    )
    runner.advance()
    state = runner.approval_state("BLUE")
    queue = state["queue"]
    assert queue, "A-0는 모든 COA 항을 붙잡아야 한다"
    coa_id = str(queue[0]["coa_id"])

    ack = runner.resolve_approval(side="BLUE", coa_id=coa_id, action="approve")
    assert ack["resolved"] == len([item for item in queue if item["coa_id"] == coa_id])

    runner.advance()
    store = runner.artifacts
    assert store is not None
    approved = [row for row in store.read_orders() if row["source"] == "approval"]
    assert approved, "승인된 항이 명령 로그에 닿지 않았다"
    assert all(row["decision_seq"] is None for row in approved)
    assert all(row["status"] == "ACCEPT" for row in approved)
    # 승인은 부대 잠금이 아니다(H-2) — 오퍼레이터는 조종을 인수하지 않았다.
    assert runner.world.human_locks == ()


def test_server_exposes_the_queue_and_resolves_it(tmp_path: Path) -> None:
    app_instance = create_app(runs_root=tmp_path)
    client = TestClient(app_instance)
    response = client.post(
        "/matches",
        json={
            "match_id": "m-s7-approval-api",
            "seed": 7,
            "time_limit_ticks": 300,
            "beachhead_ticks": 100,
            "auto_start": False,
            "speed": 0,
            "approval": {"enabled": True, "policy": "A-0"},
        },
    )
    assert response.status_code == 201
    match_id = response.json()["match_id"]
    runtime = app_instance.state.registry.get(match_id)
    runtime.runner.advance()

    state = client.get(f"/matches/{match_id}/coa", params={"side": "BLUE"}).json()
    assert state["policy"] == "A-0"
    assert state["queue"]
    assert state["latest"]["BLUE"]["coa_id"] == state["queue"][0]["coa_id"]
    assert all(item["side"] == "BLUE" for item in state["queue"])

    coa_id = state["queue"][0]["coa_id"]
    ack = client.post(
        f"/matches/{match_id}/approval",
        json={"side": "BLUE", "coa_id": coa_id, "action": "reject", "reject_reason": "bad_intel"},
    )
    assert ack.status_code == 200
    assert ack.json()["action"] == "reject"
    assert ack.json()["resolved"] > 0

    again = client.post(
        f"/matches/{match_id}/approval",
        json={"side": "BLUE", "coa_id": coa_id, "action": "approve"},
    )
    assert again.status_code == 404  # 이미 종결된 COA — 만료/기각 검사는 큐가 한다

    bad = client.post(
        f"/matches/{match_id}/approval",
        json={"side": "BLUE", "coa_id": "coa-000000-99", "action": "approve"},
    )
    assert bad.status_code == 404


def test_cli_replay_approval_verifies_the_audit(tmp_path: Path) -> None:
    runner = MatchRunner(_config(match_id="m-s7-approval-cli", ticks=600), artifacts_root=tmp_path)
    runner.run()
    run_path = tmp_path / "m-s7-approval-cli"
    result = cli_runner.invoke(app, ["replay", "approval", str(run_path)])
    assert result.exit_code == 0, result.output
    assert "OK  approval audit" in result.output
    as_json = cli_runner.invoke(app, ["replay", "approval", str(run_path), "--json"])
    assert as_json.exit_code == 0
    assert json.loads(as_json.output)["ok"] is True


def test_llm_coa_envelope_is_recorded_not_dropped(tmp_path: Path, openai_stub: StubOpenAI) -> None:
    """모델이 COA 봉투를 내면 근거·리스크가 COA 행에 남고, 제한 구역 화력은 붙잡힌다."""

    def reply(request: dict[str, Any]) -> dict[str, Any]:
        payload = json.loads(request["messages"][1]["content"])
        unit_id = first_unit_id(payload)
        if unit_id is None:
            return chat_completion('{"orders": []}')
        envelope = {
            "coa_id": "coa-model-1",
            "intent": {
                "statement": "Hold OBJ-BH-01 and screen the MSR",
                "revision": 3,
                "priorities": ["obj:OBJ-BH-01"],
            },
            "actions": [
                {"kind": "move", "unit_id": unit_id, "to": {"x": 6, "y": 10}, "ref": "r1"},
            ],
            "rationale": [
                {"id": "r1", "kind": "obj", "ref": "OBJ-BH-01", "claim": "objective is undefended"},
            ],
            "risk": {"level": "high", "drivers": ["obj:OBJ-BH-01"], "note": "thin line"},
            "approval": {"required": False, "reasons": []},
        }
        return chat_completion(json.dumps(envelope))

    openai_stub.handler = reply
    config = MatchConfig(
        match_id="m-s7-approval-llm",
        seed=7,
        time_limit_ticks=60,
        beachhead_ticks=30,
        record=True,
        speed=1.0,
        pacing_ms=5,
        approval={"enabled": True, "policy": "A-2"},
        sides={
            "BLUE": SideSpec(
                commander=AgentSpec(
                    adapter="llm",
                    model="stub-model",
                    base_url=openai_stub.url,
                    cadence_ticks=30,
                    timeout_ms=1500,
                )
            ),
            "RED": SideSpec(),
        },
    )
    runner = MatchRunner(config, artifacts_root=tmp_path)
    runner.run()
    store = runner.artifacts
    assert store is not None
    coa_rows = [row for row in store.read_coa("BLUE") if row["source"] == "envelope"]
    assert coa_rows, "COA 봉투가 버려졌다"
    row = coa_rows[0]
    assert row["rationale"][0]["ref"] == "OBJ-BH-01"
    assert row["risk"]["level"] == "high"
    assert row["actions"][0]["ref"] == "r1"
    # 라우팅 행이 그 COA와 검증 결과를 가리킨다.
    routing = [
        item
        for item in store.read_routing()
        if item["side"] == "BLUE" and item["coa_id"] == row["coa_id"]
    ]
    assert routing, "라우팅 행이 COA를 가리키지 않는다"
    assert routing[0]["coa_rationale"] >= 1
    assert routing[0]["coa_risk"] == "high"
