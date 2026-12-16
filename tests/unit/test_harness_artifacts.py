"""단위: 아티팩트 저장 — 표준 레이아웃·JSONL 기록·경로 이탈 차단·리포트 렌더."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandgrid.harness.artifacts import ARTIFACT_NAMES, ArtifactStore, render_report


def test_store_creates_standard_layout(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path, "m-test-0001")
    store.create()
    store.write_manifest({"match_id": "m-test-0001", "seed": 7})
    store.append_event({"tick": 10, "kind": "CONTACT"})
    store.append_order({"tick": 10, "status": "ACCEPT"})
    store.append_lock({"tick": 10, "locks": []})
    store.write_hashes(
        [(100, "abc")],
        final_tick=100,
        final_hash="abc",
        hash_contract_version=2,
        ontology_hash="o" * 32,
        bake_hash="b" * 16,
        bake_version=1,
    )
    store.write_ontology('{"catalog_id": "cg-ontology-test-1"}')
    store.write_result({"winner": "BLUE"})
    store.write_metrics({"order_validity": 1.0})
    store.write_report("# report\n")
    # 결정 단위 신용 — 진영별 투영 파일(설계 §9.6).
    store.write_credit("BLUE", '{"decision_seq": 0}\n')
    store.write_credit("RED", '{"decision_seq": 0}\n')
    # 라우팅 행 — 결정별 티어·여유(설계 §8.6, P4-4).
    store.write_routing('{"decision_seq": 0, "chosen_tier": "fast"}\n')
    # COA 봉투와 오퍼레이터 감사 — 결정별 봉투·승인 큐(설계 §4.3·§4.5, P4-6).
    store.write_coa("BLUE", '{"coa_id": "coa-000000-01"}\n')
    store.write_coa("RED", '{"coa_id": "coa-000000-01"}\n')
    store.write_operator('{"event": "held"}\n')

    root = tmp_path / "m-test-0001"
    assert (root / "replay" / "events.jsonl").is_file()
    assert json.loads((root / "manifest.json").read_text())["seed"] == 7
    hashes = json.loads((root / "replay" / "hashes.json").read_text())
    assert hashes["interval_ticks"] == 100
    assert hashes["entries"] == [{"tick": 100, "hash": "abc"}]
    assert hashes["final"] == {"tick": 100, "hash": "abc"}
    # 해시 계약 v2 — 헤더만 읽어도 어느 온톨로지·어느 bake로 돈 판인지 안다(H-3).
    assert hashes["hash_contract_version"] == 2
    assert hashes["ontology_hash"] == "o" * 32
    assert hashes["bake_hash"] == "b" * 16
    # 카탈로그 원문 스냅샷 — 리플레이 자기완결의 근거(H-5).
    assert store.read_ontology_text() is not None
    listed = {row["name"] for row in store.listing()}
    assert listed == set(ARTIFACT_NAMES)
    assert store.read_coa("BLUE") == ({"coa_id": "coa-000000-01"},)
    assert store.read_operator() == ({"event": "held"},)


def test_jsonl_appends_are_readable(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path, "m-test-0002")
    store.create()
    store.append_order({"tick": 1})
    store.append_order({"tick": 2})
    rows = store.read_orders()
    assert [row["tick"] for row in rows] == [1, 2]
    assert store.read_events() == ()
    assert store.read_locks() == ()


def test_invalid_match_id_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        ArtifactStore(tmp_path, "../escape")
    with pytest.raises(ValueError):
        ArtifactStore(tmp_path, "m_ok")


def test_artifact_path_whitelist_blocks_traversal(tmp_path: Path) -> None:
    store = ArtifactStore(tmp_path, "m-test-0003")
    store.create()
    with pytest.raises(KeyError):
        store.path("../../etc/passwd")
    assert store.path("replay/hashes.json").name == "hashes.json"


def test_from_run_path_roundtrips(tmp_path: Path) -> None:
    store = ArtifactStore.from_run_path(tmp_path / "m-test-0004")
    assert store.match_id == "m-test-0004"
    assert store.root == tmp_path / "m-test-0004"


def test_render_report_states_t0_and_result() -> None:
    text = render_report(
        manifest={"match_id": "m-1", "scenario_id": "sc-east-coast-01", "seed": 7},
        result={
            "winner": "BLUE",
            "score": {"BLUE": 120, "RED": 40},
            "ticks": 500,
            "state_hash": "abc",
            "end_reason": "score",
            "duration_wall_seconds": 1.5,
        },
        metrics={
            "order_validity": 0.99,
            "msr_uptime": {"BLUE": 1.0, "RED": 0.8},
            "orders": {"by_reason": {"EXPIRED": 2}},
            "human": {"orders": 3},
            "decisions": {"timeout": 1},
        },
        scenes=[{"tick": 42, "kind": "COMMS_SEVERED", "summary": "jamming"}],
    )
    assert "m-1" in text
    assert "BLUE" in text
    assert "T0" in text
    assert "EXPIRED" in text
    assert "COMMS_SEVERED" in text
