"""결정론 회귀 — 같은 시드는 같은 해시(N-9), 골든 해시 기준선."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from commandgrid.agents import RuleBotAdapter
from commandgrid.core.tick import run_ticks
from commandgrid.scenarios import build_beachhead_scenario

GOLDEN = Path(__file__).resolve().parents[2] / "golden" / "hashes.json"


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
