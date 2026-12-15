"""단위: `[T2]` 실측 게이트와 스위트 예산 (AGENTS §6.5, SPEC §8.3).

게이트가 막는 것은 두 가지 사고다 — 상한 없는 지출, 그리고 스텁 결과의 `[T2]` 승격.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from commandgrid.evals.gate import (
    ENV_ALLOW_REAL,
    ENV_MAX_USD,
    BudgetExhausted,
    RealGate,
    RealGateError,
    SuiteBudget,
)
from commandgrid.evals.matrix import MatchupSpec, SuiteSpec
from commandgrid.evals.metrics import MatchRow
from commandgrid.evals.runner import EvalRunner


def test_gate_passes_with_flag_and_cap() -> None:
    gate = RealGate.resolve(allow_real=True, max_usd=0.05, env={})
    decision = gate.evaluate(needs_real=True)
    assert decision.real is True
    assert decision.max_usd == 0.05
    assert decision.max_usd_micro == 50_000
    assert decision.max_usd_milli == 50
    assert decision.allow_source == "cli"


def test_gate_reads_environment() -> None:
    gate = RealGate.resolve(env={ENV_ALLOW_REAL: "1", ENV_MAX_USD: "0.02"})
    decision = gate.evaluate(needs_real=True)
    assert decision.real is True
    assert decision.max_usd_micro == 20_000
    assert decision.max_usd_milli == 20
    assert decision.allow_source == "env"


def test_gate_blocks_without_allow_flag() -> None:
    gate = RealGate.resolve(env={ENV_MAX_USD: "0.05"})
    with pytest.raises(RealGateError, match=ENV_ALLOW_REAL):
        gate.evaluate(needs_real=True)


def test_gate_blocks_without_cap() -> None:
    gate = RealGate.resolve(allow_real=True, env={})
    with pytest.raises(RealGateError, match=ENV_MAX_USD):
        gate.evaluate(needs_real=True)


def test_gate_blocks_zero_cap() -> None:
    gate = RealGate.resolve(allow_real=True, max_usd=0.0, env={})
    with pytest.raises(RealGateError, match="greater than 0"):
        gate.evaluate(needs_real=True)


def test_gate_rejects_non_numeric_cap() -> None:
    with pytest.raises(RealGateError, match=ENV_MAX_USD):
        RealGate.resolve(env={ENV_MAX_USD: "five dollars"})


def test_rulebot_suite_needs_no_gate() -> None:
    decision = RealGate.resolve(env={}).evaluate(needs_real=False)
    assert decision.real is False
    assert decision.max_usd is None


def test_budget_stops_before_overrunning() -> None:
    budget = SuiteBudget(limit_micro=10_000)
    budget.charge(4_000)
    budget.assert_can_start(projected_micro=4_000)  # 8,000 <= 10,000
    budget.charge(5_000)
    with pytest.raises(BudgetExhausted):
        budget.assert_can_start(projected_micro=5_000)  # 9,000 + 5,000 > 10,000
    summary = budget.summary()
    assert summary.spent_usd == 0.009
    assert summary.overrun is False
    assert summary.stopped_early is False


def test_budget_reports_overrun_honestly() -> None:
    budget = SuiteBudget(limit_micro=3_000)
    budget.charge(5_000)
    assert budget.overrun is True
    summary = budget.summary()
    assert summary.spent_usd == 0.005
    assert summary.limit_usd == 0.003
    assert summary.stopped_early is True
    assert summary.note is not None


def test_budget_without_limit_only_counts() -> None:
    budget = SuiteBudget(None)
    budget.charge(123)
    assert budget.remaining_micro is None
    assert budget.summary().limit_usd is None
    budget.assert_can_start(projected_micro=10**9)


def _fake_row(cost_micro: int, seed: int) -> MatchRow:
    return MatchRow(
        match_id=f"m-{seed:02d}-fake-b",
        matchup="fake",
        seed=seed,
        a_agent="rulebot",
        b_agent="rulebot",
        a_side="BLUE",
        winner_side="BLUE",
        winner_agent="rulebot",
        ticks=10,
        end_reason="score",
        stopped=False,
        cost_usd_micro=cost_micro,
        cost_usd_milli=cost_micro // 1000,
    )


def test_runner_stops_on_budget_and_counts_only_run_matches(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """예산이 모자라면 다음 매치를 시작하지 않고, `n`은 실제로 돈 매치 수로 남는다."""

    def fake_run_one(
        self: EvalRunner, matchup: MatchupSpec, seed: int, a_side: Any, budget: SuiteBudget
    ) -> MatchRow:
        return _fake_row(3_000, seed)

    monkeypatch.setattr(EvalRunner, "_run_one", fake_run_one)
    spec = SuiteSpec(
        id="budget",
        seeds=(7, 8, 9),
        ticks=10,
        swap=False,
        record=False,
        matchups=(MatchupSpec(name="fake", blue="rulebot", red="rulebot"),),
        budget={"max_usd": 0.007, "price_usd_micro_per_1k_in": 1000},
    )
    result = EvalRunner(spec, gate=RealGate.resolve(env={}), runs_root=tmp_path / "runs").run()
    summary = result.matchups[0]
    assert summary.n == 2
    assert [row.seed for row in summary.matches] == [7, 8]
    assert summary.stopped_by_budget is True
    assert result.report.budget.spent_usd == 0.006
    assert result.report.budget.stopped_early is True


def test_runner_rejects_human_track_without_recording() -> None:
    spec = SuiteSpec(
        id="human",
        seeds=(7,),
        ticks=10,
        record=False,
        matchups=(MatchupSpec(name="h", human="scripted"),),
    )
    with pytest.raises(ValueError, match="record = true"):
        EvalRunner(spec, gate=RealGate.resolve(env={})).run()
