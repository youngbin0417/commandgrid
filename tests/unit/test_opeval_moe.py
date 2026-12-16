"""단위: MOE 벡터·임무 성공 판정 — 설계 §11.3 (P4-8)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from commandgrid.evals.opeval.moe import (
    MoeConfig,
    MoeError,
    MoeSampler,
    aggregate,
    force_preservation,
    load_moe_config,
    moe_for,
    msr_uptime_milli,
    objective_attainment,
    parse_moe_config,
    rationale_stats,
    readiness,
    scenario_objective_weights,
)


def test_objective_attainment_is_normalised() -> None:
    # score = Σ w x held. 8 가중치 합 x 1000틱 = 8000 이면 1000(전부 점유).
    assert objective_attainment(8000, 8, 1000) == 1000
    assert objective_attainment(4000, 8, 1000) == 500
    assert objective_attainment(0, 8, 1000) == 0
    # 0으로 나누지 않는다.
    assert objective_attainment(10, 0, 0) == 1000


def test_force_preservation_boundaries() -> None:
    assert force_preservation(0, 0) == 0
    assert force_preservation(1000, 2000) == 500
    assert force_preservation(4000, 2000) == 1000
    assert force_preservation(2000, 2000) == 1000


def test_readiness_averages_two_uptimes() -> None:
    assert readiness(800, 600) == 700
    assert readiness(-5, 600) == 300


def test_mission_success_requires_every_threshold() -> None:
    config = MoeConfig()
    assert config.success(600, 600, 700)
    assert not config.success(599, 600, 700)
    assert not config.success(600, 599, 700)
    assert not config.success(600, 600, 699)


def test_moe_config_parsing_and_validation() -> None:
    config = parse_moe_config(
        {
            "success": {"objective_attainment_min": 500, "readiness_min": 650},
            "objective_weight": {"OBJ-A": 2},
        }
    )
    assert config.objective_attainment_min == 500
    assert config.force_preservation_min == 600
    assert config.readiness_min == 650
    config.validate_against({"OBJ-A": 2})
    with pytest.raises(MoeError):
        config.validate_against({"OBJ-A": 3})
    with pytest.raises(MoeError):
        parse_moe_config({})
    with pytest.raises(MoeError):
        parse_moe_config({"success": {"objective_attainment_min": 2_000}})
    with pytest.raises(MoeError):
        parse_moe_config({"success": {"attainment": 600}})


def test_load_moe_config_reads_committed_judge() -> None:
    config = load_moe_config("opeval/scenarios/sc-east-coast-01/moe.toml")
    assert config.objective_weight == {"OBJ-BH-01": 2, "OBJ-RG-02": 5}
    with pytest.raises(MoeError):
        load_moe_config("opeval/scenarios/nope/moe.toml")


def test_rationale_stats_distinguishes_none_from_zero() -> None:
    assert rationale_stats(()) == (None, 0)
    assert rationale_stats([{"verdict": {"coverage_milli": 0, "dropped_rationale": []}}]) == (0, 0)
    rows = [
        {"verdict": {"coverage_milli": 1000, "dropped_rationale": []}},
        {"verdict": {"coverage_milli": 800, "dropped_rationale": ["r-1"]}},
    ]
    assert rationale_stats(rows) == (900, 1)


def test_msr_uptime_milli_from_metrics() -> None:
    metrics = {"msr_uptime": {"BLUE": 0.87, "RED": None}}
    assert msr_uptime_milli(metrics, "BLUE") == 870
    assert msr_uptime_milli(metrics, "RED") == 0
    assert msr_uptime_milli({}, "BLUE") == 0


def test_moe_for_carries_sources() -> None:
    config = MoeConfig()
    values = moe_for(
        config,
        side="BLUE",
        score=4000,
        ticks=1000,
        weight_sum=8,
        live_strength=900,
        initial_strength=1000,
        metrics={"msr_uptime": {"BLUE": 0.9}},
        comms_uptime_milli=800,
        coa_rows=[{"verdict": {"coverage_milli": 1000, "dropped_rationale": []}}],
    )
    assert values.objective_attainment == 500
    assert values.force_preservation == 900
    assert values.readiness == 850
    assert values.rationale_coverage_milli == 1000
    assert not values.mission_success  # 목표 달성 500 < 600
    payload = values.as_dict()
    assert payload["source"]["msr_uptime_milli"] == 900
    assert payload["source"]["comms_uptime_milli"] == 800


def test_sampler_counts_severed_as_downtime() -> None:
    sampler = MoeSampler()

    def world(comms: tuple[str, str]) -> SimpleNamespace:
        return SimpleNamespace(
            formations=(
                SimpleNamespace(side="BLUE", comms=comms[0]),
                SimpleNamespace(side="RED", comms=comms[1]),
            )
        )

    sampler.sample(world(("LINKED", "SEVERED")))
    sampler.sample(world(("DEGRADED", "SEVERED")))
    sampler.sample(world(("SEVERED", "LINKED")))
    assert sampler.comms_uptime_milli("BLUE") == 666
    assert sampler.comms_uptime_milli("RED") == 333
    assert sampler.as_dict()["ticks"] == {"BLUE": 3, "RED": 3}


def test_aggregate_reports_n_and_means() -> None:
    config = MoeConfig()
    rows = [
        moe_for(
            config,
            side="BLUE",
            score=4000,
            ticks=1000,
            weight_sum=8,
            live_strength=1000,
            initial_strength=1000,
            metrics={},
            comms_uptime_milli=1000,
        )
        for _ in range(2)
    ]
    summary = aggregate(rows)
    assert summary["n"] == 2
    assert summary["objective_attainment"] == 500
    assert summary["mission_success_rate"] == 0.0
    assert summary["rationale_coverage_milli"] is None
    assert aggregate([])["n"] == 0


def test_scenario_weights_read_from_world() -> None:
    world = SimpleNamespace(objectives=(SimpleNamespace(objective_id="OBJ-A", weight=2),))
    assert scenario_objective_weights(world) == {"OBJ-A": 2}


def test_committed_judge_files_exist_for_both_scenarios() -> None:
    for scenario in ("sc-east-coast-01", "sc-ridge-defense-01"):
        path = Path("opeval/scenarios") / scenario / "moe.toml"
        assert load_moe_config(path).objective_weight
