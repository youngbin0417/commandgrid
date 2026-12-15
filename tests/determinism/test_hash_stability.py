"""결정론 회귀 — 같은 시드는 같은 해시(N-9), 골든 해시 기준선."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.tick import run_ticks
from commandgrid.scenarios import build_beachhead_scenario, build_ridge_defense_scenario

GOLDEN = Path(__file__).resolve().parents[2] / "golden" / "hashes.json"

#: PR #6(온톨로지 카탈로그) 이전 엔진의 기준선. 카탈로그 전환이 **동작을 바꾸지 않았음**을
#: 보이는 고정값이다 — 상태에서 `ontology`만 빼면 같은 해시가 나와야 한다.
PRE_CATALOG_HASHES = {7: "ec16bc256179721ef0cb3914", 11: "226e75ddc07622b527fdfb52"}
GOLDEN_RIDGE = Path(__file__).resolve().parents[2] / "golden" / "ridge-defense.json"


@pytest.mark.determinism
def test_same_seed_same_hash() -> None:
    def run() -> str:
        world, _ = run_ticks(
            build_beachhead_scenario(seed=7),
            {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
            600,
        )
        return world.state_hash()

    assert run() == run()


@pytest.mark.determinism
def test_different_seed_differs() -> None:
    def run(seed: int) -> str:
        world, _ = run_ticks(
            build_beachhead_scenario(seed=seed),
            {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
            600,
        )
        return world.state_hash()

    assert run(7) != run(11)


@pytest.mark.determinism
def test_golden_hashes_unchanged() -> None:
    golden = json.loads(GOLDEN.read_text())
    for seed, expected in golden.items():
        world, hashes = run_ticks(
            build_beachhead_scenario(seed=int(seed)),
            {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
            600,
        )
        assert world.state_hash() == expected["final_hash"], f"seed {seed} drifted"
        assert list(hashes) == expected["every_100_ticks"]


@pytest.mark.determinism
def test_golden_ridge_hashes_unchanged() -> None:
    """두 번째 시나리오도 기준선을 가진다 — 전장을 늘려도 리플레이 회귀를 잡는다."""
    golden = json.loads(GOLDEN_RIDGE.read_text())
    for seed, expected in golden.items():
        world, hashes = run_ticks(
            build_ridge_defense_scenario(seed=int(seed)),
            {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
            600,
        )
        assert world.state_hash() == expected["final_hash"], f"seed {seed} drifted"
        assert list(hashes) == expected["every_100_ticks"]


def _hash_without_catalog(world: object) -> str:
    """상태 해시에서 온톨로지만 제외한다 — PR #6 이전 엔진과 비교하기 위한 사본."""
    import hashlib
    import json

    data = world.model_dump(mode="json")  # type: ignore[attr-defined]
    data.pop("ontology", None)
    blob = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.blake2b(blob.encode(), digest_size=12).hexdigest()


@pytest.mark.determinism
def test_catalog_migration_preserved_behaviour() -> None:
    """카탈로그 전환은 수치를 옮겼을 뿐 바꾸지 않았다(PR #6, BALANCE.md)."""
    for seed, expected in PRE_CATALOG_HASHES.items():
        world, _ = run_ticks(
            build_beachhead_scenario(seed=seed),
            {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")},
            600,
        )
        assert _hash_without_catalog(world) == expected, f"seed {seed} behaviour drifted"
        # 카탈로그가 상태에 있으므로 새 해시는 달라야 한다(데이터 변경이 해시에 반영된다).
        assert world.state_hash() != expected
