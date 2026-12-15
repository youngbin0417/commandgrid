"""Evals — 여러 모델·룰봇을 같은 조건에서 붙여 숫자로 비교한다 (SPEC §8, Phase 3).

- `matrix`: 스위트 정의(TOML) — 시나리오·시드·매치업·인간 트랙·예산
- `runner`: 매치업 x 시드 x 좌석 실행, 예산 집행
- `metrics`: §8.2 지표 추출·집계 (Wilson 95% CI, 미측정은 `None`)
- `gate`: `[T2]` 실측 게이트 — `CG_ALLOW_REAL` + `CG_MAX_USD`
- `pilot`: 스크립트 인간 대역(결정론적 H-1~H-6 경로)
- `report`: `report.json`·`report.md` (주장과 증거의 분리, §8.4)
"""

from __future__ import annotations

from .gate import BudgetExhausted, GateDecision, RealGate, RealGateError, SuiteBudget
from .matrix import MatchupSpec, SuiteBudgetSpec, SuiteSpec, parse_seeds
from .metrics import MatchRow, MatchupSummary, SideUsage, WilsonInterval, wilson_interval
from .pilot import ScriptedPilot
from .report import SuiteMeta, SuiteReport, build_standings, render_markdown, write_report
from .runner import EvalRunner, EvalRunResult, side_spec_for

__all__ = [
    "BudgetExhausted",
    "EvalRunResult",
    "EvalRunner",
    "GateDecision",
    "MatchRow",
    "MatchupSpec",
    "MatchupSummary",
    "RealGate",
    "RealGateError",
    "ScriptedPilot",
    "SideUsage",
    "SuiteBudget",
    "SuiteBudgetSpec",
    "SuiteMeta",
    "SuiteReport",
    "SuiteSpec",
    "WilsonInterval",
    "build_standings",
    "parse_seeds",
    "render_markdown",
    "side_spec_for",
    "wilson_interval",
    "write_report",
]
