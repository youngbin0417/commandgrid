"""단위: Evals 스위트 정의 — 시드 파싱·토너먼트·좌석 스왑·실행 전 계약 검사 (SPEC §8.1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from commandgrid.evals.matrix import (
    MatchupSpec,
    SuiteSpec,
    parse_seeds,
    slug,
)


def test_parse_seeds_range_and_list() -> None:
    assert parse_seeds("7-9") == (7, 8, 9)
    assert parse_seeds("7,9,7") == (7, 9)
    assert parse_seeds(" 11 ") == (11,)


@pytest.mark.parametrize("text", ["", " ", "9-7", "a-b", "7,,x"])
def test_parse_seeds_rejects_garbage(text: str) -> None:
    with pytest.raises(ValueError):
        parse_seeds(text)


def test_slug_is_path_safe() -> None:
    assert slug("llm:model-a@http://x") == "llm-model-a-http-x"
    assert slug("###") == "x"


def test_tournament_expands_round_robin_pairs() -> None:
    spec = SuiteSpec(id="t", tournament=("rulebot", "llm:model-a", "llm:model-b"))
    names = [matchup.name for matchup in spec.expanded_matchups()]
    assert names == [
        "rulebot-vs-llm-model-a",
        "rulebot-vs-llm-model-b",
        "llm-model-a-vs-llm-model-b",
    ]
    assert all(matchup.blue != matchup.red for matchup in spec.expanded_matchups())


def test_declared_matchup_wins_over_tournament_name() -> None:
    spec = SuiteSpec(
        id="t",
        matchups=(MatchupSpec(name="rulebot-vs-llm-model-a", blue="rulebot", red="llm:model-a"),),
        tournament=("rulebot", "llm:model-a"),
    )
    assert len(spec.expanded_matchups()) == 1


def test_seats_follow_swap() -> None:
    matchup = MatchupSpec(name="a-vs-b", blue="rulebot", red="rulebot")
    assert SuiteSpec(id="t", swap=True).seats_for(matchup) == ("BLUE", "RED")
    assert SuiteSpec(id="t", swap=False).seats_for(matchup) == ("BLUE",)
    assert SuiteSpec(id="t").seats_for(matchup.model_copy(update={"swap": False})) == ("BLUE",)


def test_match_ids_are_artifact_safe_and_unique() -> None:
    spec = SuiteSpec(id="t")
    matchup = MatchupSpec(name="a-very-long-matchup-name-that-needs-trimming", blue="x", red="y")
    blue = spec.match_id_for(matchup, 7, "BLUE")
    red = spec.match_id_for(matchup, 7, "RED")
    assert blue != red
    assert blue.startswith("m-07-")
    assert len(blue) <= 32
    assert blue.replace("-", "").isalnum() and blue.islower()


def test_validate_requires_matchups() -> None:
    with pytest.raises(ValueError, match="no matchups"):
        SuiteSpec(id="t").validate_for_run()


def test_t2_evidence_requires_real_model() -> None:
    spec = SuiteSpec(
        id="t",
        evidence="T2",
        real=False,
        matchups=(MatchupSpec(name="rb", blue="rulebot", red="rulebot"),),
    )
    with pytest.raises(ValueError, match="T2"):
        spec.validate_for_run()


def test_real_run_requires_price_card() -> None:
    """단가가 0이면 비용이 0으로 남아 USD 상한이 아무것도 막지 못한다 — 게이트 뒤에서 거부한다."""
    spec = SuiteSpec(
        id="t",
        real=True,
        matchups=(MatchupSpec(name="m", blue="llm", red="rulebot"),),
    )
    spec.validate_for_run()
    with pytest.raises(ValueError, match="price card"):
        spec.validate_for_real()


def test_accelerated_speed_rejected_for_llm() -> None:
    spec = SuiteSpec(
        id="t",
        real=False,
        speed=0,
        matchups=(MatchupSpec(name="m", blue="llm", red="rulebot"),),
    )
    with pytest.raises(ValueError, match="speed = 0"):
        spec.validate_for_run()


def test_from_toml_reads_the_shipped_matrices() -> None:
    root = Path(__file__).resolve().parents[2]
    smoke = SuiteSpec.from_toml(root / "evals" / "smoke.toml")
    assert smoke.id == "t0-smoke"
    assert smoke.evidence == "T0"
    assert smoke.needs_real is False
    assert [m.name for m in smoke.expanded_matchups()] == ["rb-vs-rb", "rb-vs-rb-human"]
    human = smoke.expanded_matchups()[1]
    assert human.human == "scripted"
    assert human.human_at_ticks == (60, 900)

    gate = SuiteSpec.from_toml(root / "evals" / "t2-gate.toml")
    assert gate.evidence == "T2" and gate.real is True
    assert gate.budget.max_usd == 0.08
    assert gate.budget.prices_configured
    assert gate.ticks == 80
    assert gate.timeout_ms == 4000
    assert gate.budget.max_calls_per_side == 40
    gate.validate_for_run()


def test_evidence_defaults_to_t0_for_rulebot_suite() -> None:
    spec = SuiteSpec(id="t", matchups=(MatchupSpec(name="rb", blue="rulebot", red="rulebot"),))
    assert spec.resolved_evidence == "T0"
    assert spec.resolved_speed == 0.0


def test_evidence_defaults_to_t2_for_real_llm_suite() -> None:
    spec = SuiteSpec(
        id="t",
        real=True,
        budget={"max_usd": 0.05, "price_usd_milli_per_1k_in": 1},
        matchups=(MatchupSpec(name="m", blue="llm", red="rulebot"),),
    )
    assert spec.resolved_evidence == "T2"
    assert spec.resolved_speed == 1.0
