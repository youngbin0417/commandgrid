"""단위: 리플레이 재현 — `ReplayPlayer`가 해시 체인과 같은 상태를 만든다 (SPEC §5.4, §7.4)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from commandgrid.harness.artifacts import ArtifactStore
from commandgrid.harness.replay import ReplayPlayer, load_timeline, verify_replay
from commandgrid.harness.runner import MatchConfig, MatchRunner

TICKS = 400


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> ArtifactStore:
    root = tmp_path_factory.mktemp("runs")
    config = MatchConfig(
        match_id="m-replay-player",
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


def test_player_matches_every_recorded_hash(store: ArtifactStore) -> None:
    player = ReplayPlayer(store, anchor_every=50)
    timeline = load_timeline(store)
    entries = sorted(timeline.hash_entries.items())
    assert entries, "recorded run must contain hash entries"
    for tick, expected in entries:
        world = player.world_at(tick)
        assert world.tick == tick
        assert world.state_hash() == expected, f"hash mismatch at tick {tick}"


def test_player_final_state_matches_hashes_final(store: ArtifactStore) -> None:
    player = ReplayPlayer(store)
    timeline = load_timeline(store)
    world = player.world_at(player.final_tick)
    assert world.tick == timeline.final_tick
    if timeline.final_hash is not None:
        assert world.state_hash() == timeline.final_hash


def test_player_seek_is_order_independent(store: ArtifactStore) -> None:
    """앞으로 갔다 뒤로 갔다 해도 같은 틱은 같은 해시다(앵커·커서 캐시가 상태를 바꾸지 않는다)."""
    player = ReplayPlayer(store, anchor_every=100)
    forward = player.world_at(350).state_hash()
    player.world_at(375)
    backward = player.world_at(350).state_hash()
    player.world_at(0)
    again = player.world_at(350).state_hash()
    assert forward == backward == again


def test_player_clamps_out_of_range_ticks(store: ArtifactStore) -> None:
    player = ReplayPlayer(store)
    assert player.world_at(-5).tick == 0
    assert player.world_at(10**6).tick == player.final_tick


def test_verify_replay_still_matches_after_timeline_refactor(store: ArtifactStore) -> None:
    verification = verify_replay(store)
    assert verification.ok is True
    assert verification.checked_hashes > 0


@pytest.mark.parametrize("content", [None, "{}"])
def test_verify_replay_rejects_missing_or_empty_hashes(
    store: ArtifactStore, tmp_path: Path, content: str | None
) -> None:
    """해시 기록이 없거나 비어 있으면 0건 검증을 성공으로 보고하지 않는다(#33)."""
    source = store.root
    run_copy = tmp_path / "runs" / source.name
    shutil.copytree(source, run_copy)
    hashes = run_copy / "replay" / "hashes.json"
    if content is None:
        hashes.unlink()
    else:
        hashes.write_text(content, encoding="utf-8")

    verification = verify_replay(ArtifactStore.from_run_path(run_copy))

    assert verification.ok is False
    assert verification.checked_hashes == 0
    assert verification.reason == "no recorded hashes to verify"


def test_manifest_records_the_ontology_hash_and_bake(store: ArtifactStore) -> None:
    """리플레이는 같은 카탈로그·같은 bake에서만 성립한다 — 매니페스트가 둘 다 남긴다(H-2)."""
    manifest = store.read_json("manifest.json")
    timeline = load_timeline(store)
    assert manifest["hash_contract_version"] == 2
    assert manifest["ontology_hash"] == timeline.world.ontology_hash
    assert manifest["ontology_bake_hash"] == timeline.world.bake_hash
    assert manifest["ontology_bake_version"] == 1
    assert len(str(manifest["ontology_hash"])) == 32
    assert len(str(manifest["ontology_bake_hash"])) == 16
    # deprecated 별칭은 같은 값이다(기존 도구 호환).
    assert manifest["catalog_hash"] == manifest["ontology_hash"]


def test_verify_replay_reports_an_ontology_hash_mismatch(
    store: ArtifactStore, tmp_path: Path
) -> None:
    """카탈로그가 다른 리플레이는 '해시 불일치'가 아니라 2순위 사유로 알려 준다(H-4)."""
    source = store.root
    run_copy = tmp_path / "runs" / source.name
    shutil.copytree(source, run_copy)
    manifest = json.loads((run_copy / "manifest.json").read_text())
    manifest["ontology_hash"] = "0" * 32
    (run_copy / "manifest.json").write_text(json.dumps(manifest))

    verification = verify_replay(ArtifactStore.from_run_path(run_copy))

    assert verification.ok is False
    assert verification.reason == "ontology_hash mismatch"
    assert verification.expected == "0" * 32


def test_verify_replay_reports_a_bake_mismatch(store: ArtifactStore, tmp_path: Path) -> None:
    """카탈로그가 같아도 bake 코드가 다르면 3순위 사유로 갈린다 — 엔진 수치 해석의 회귀(R-17)."""
    source = store.root
    run_copy = tmp_path / "runs" / source.name
    shutil.copytree(source, run_copy)
    manifest = json.loads((run_copy / "manifest.json").read_text())
    manifest["ontology_bake_hash"] = "f" * 16
    (run_copy / "manifest.json").write_text(json.dumps(manifest))

    verification = verify_replay(ArtifactStore.from_run_path(run_copy))

    assert verification.ok is False
    assert verification.reason == "bake mismatch"


def test_verify_replay_reports_a_contract_version_mismatch(
    store: ArtifactStore, tmp_path: Path
) -> None:
    """구 아티팩트(계약 v1)는 1순위에서 멈춘다 — 해시 체인까지 가지 않는다."""
    source = store.root
    run_copy = tmp_path / "runs" / source.name
    shutil.copytree(source, run_copy)
    manifest = json.loads((run_copy / "manifest.json").read_text())
    manifest.pop("hash_contract_version", None)
    (run_copy / "manifest.json").write_text(json.dumps(manifest))

    verification = verify_replay(ArtifactStore.from_run_path(run_copy))

    assert verification.ok is False
    assert verification.reason == "hash contract version mismatch"
    assert verification.checked_hashes == 0


def test_artifact_ontology_snapshot_is_the_catalog_source(
    store: ArtifactStore, tmp_path: Path
) -> None:
    """리플레이는 **아티팩트의 카탈로그 원문**으로 세계를 만든다(H-5).

    코드의 현재 카탈로그가 아니라 기록된 원문이 쓰이는지 확인한다 — 그래야 데이터가 바뀐 뒤에도
    과거 교전이 자기 카탈로그로 재생된다.
    """
    source = store.root
    run_copy = tmp_path / "runs" / source.name
    shutil.copytree(source, run_copy)
    recorded = json.loads((run_copy / "ontology.json").read_text())

    original = load_timeline(ArtifactStore.from_run_path(run_copy)).world
    powered = int(original.baked.power_of("ARMOR"))

    # 카탈로그 한 값을 바꿔 아티팩트에 다시 쓴다.
    for unit in recorded["unit_types"]:
        if unit["unit_type"] == "ARMOR":
            unit["base_power"] += 1
    (run_copy / "ontology.json").write_text(json.dumps(recorded))

    changed = load_timeline(ArtifactStore.from_run_path(run_copy)).world
    assert changed.baked.power_of("ARMOR") == powered + 1
    assert changed.ontology_hash != original.ontology_hash
    # 매니페스트는 원래 지문을 들고 있으므로 검증은 2순위에서 멈춘다(해시 체인보다 앞).
    verification = verify_replay(ArtifactStore.from_run_path(run_copy))
    assert verification.ok is False
    assert verification.reason == "ontology_hash mismatch"


def test_ontology_snapshot_is_listed_in_the_artifacts(store: ArtifactStore) -> None:
    names = {row["name"] for row in store.listing()}
    assert "ontology.json" in names
    text = store.read_ontology_text()
    assert text is not None
    assert json.loads(text)["catalog_id"].startswith("cg-ontology-")
