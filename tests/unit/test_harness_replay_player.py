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


def test_manifest_records_the_ontology_catalog_hash(store: ArtifactStore) -> None:
    """리플레이는 같은 카탈로그에서만 성립한다 — 매니페스트가 지문을 남긴다(PR #6)."""
    manifest = store.read_json("manifest.json")
    timeline = load_timeline(store)
    assert manifest["catalog_hash"] == timeline.world.catalog_hash
    assert len(str(manifest["catalog_hash"])) == 32


def test_verify_replay_reports_a_catalog_mismatch(store: ArtifactStore, tmp_path: Path) -> None:
    """카탈로그가 다른 리플레이는 '해시 불일치'가 아니라 '카탈로그 불일치'로 알려 준다."""
    source = store.root
    run_copy = tmp_path / "runs" / source.name
    shutil.copytree(source, run_copy)
    manifest = json.loads((run_copy / "manifest.json").read_text())
    manifest["catalog_hash"] = "0" * 32
    (run_copy / "manifest.json").write_text(json.dumps(manifest))

    verification = verify_replay(ArtifactStore.from_run_path(run_copy))

    assert verification.ok is False
    assert verification.reason == "ontology catalog mismatch"
    assert verification.expected == "0" * 32
