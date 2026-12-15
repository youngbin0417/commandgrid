"""Evals 스위트 실행기 — 매치업 x 시드 x 좌석, 그리고 예산 (SPEC §8.1·§8.3).

실행은 **순차**다. 병렬로 돌리면 예산 계상이 경합하고, 실제 모델 호출에서는 지출을 한 곳에서
세는 것이 안전하다. 대신 매치 하나가 끝날 때마다 `on_match` 콜백으로 진행을 알린다.

세 가지를 지킨다.

1. 조건은 매치마다 같다 — 같은 시나리오·틱 상한, 좌석만 바꾼다(진영 스왑).
2. 예산은 시작 전에 본다 — 직전 매치 비용을 투영해 상한을 넘길 것 같으면 **그 매치를 시작하지
   않는다**. 상한을 넘긴 채로 끝났다면 `overrun`으로 정직하게 남긴다.
3. 실패는 데이터다 — 예산 중단이든 모델 타임아웃이든 `n`은 실제로 돈 매치 수다(AGENTS §6.3).
"""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.ids import Side
from ..harness.runner import (
    DEFAULT_BATTALION,
    DEFAULT_COMMANDER,
    SCENE_KINDS,
    BudgetSpec,
    MatchConfig,
    MatchRunner,
    SideSpec,
    merge_agent_spec,
    parse_agent_selector,
)
from .gate import BudgetExhausted, RealGate, SuiteBudget
from .matrix import MatchupSpec, SuiteSpec, agent_label
from .metrics import MatchRow, MatchupSummary, match_row, summarize_matchup
from .pilot import ScriptedPilot
from .report import (
    SCENE_LIMIT,
    SCENE_PRIORITY,
    SuiteMeta,
    SuiteReport,
    build_report,
    commit_hint,
    report_commands,
    utc_now,
)

MatchCallback = Callable[[MatchRow], None]


def _int_tick(value: Any) -> int:
    return int(value) if isinstance(value, int | float) else 0


DEFAULT_RUNS_ROOT: Path = Path("runs/evals")
#: 시나리오 기본 상륙 국면(SPEC §2.7). 짧은 게이트는 스위트가 직접 줄인다.
SCENARIO_BEACHHEAD_TICKS: int = 6_000


@dataclass(frozen=True)
class EvalRunResult:
    """실행 결과 — 리포트와 매치업 요약. CLI가 표를 찍고 파일을 쓴다."""

    report: SuiteReport
    matchups: tuple[MatchupSummary, ...]
    rows: tuple[MatchRow, ...]


def side_spec_for(selector: str) -> SideSpec:
    """선택자 → 진영 설정(사령관·부대장 모두). 기본 cadence는 유지한다."""
    parse_agent_selector(selector)  # 잘못된 선택자는 여기서 바로 실패한다
    return SideSpec(
        commander=merge_agent_spec(DEFAULT_COMMANDER, selector),
        battalion=merge_agent_spec(DEFAULT_BATTALION, selector),
        human_override=True,
    )


class EvalRunner:
    """스위트 하나를 끝까지 돌린다. 결과 파일은 CLI가 `out_dir`에 쓴다."""

    def __init__(
        self,
        spec: SuiteSpec,
        *,
        gate: RealGate | None = None,
        runs_root: Path = DEFAULT_RUNS_ROOT,
        env: Mapping[str, str] | None = None,
        suite_file: str | None = None,
        out_label: str = "evals",
        on_match: MatchCallback | None = None,
    ) -> None:
        self.spec = spec
        self.gate = gate or RealGate.resolve(env=env)
        self.runs_root = Path(runs_root)
        self.env = os.environ if env is None else env
        self.suite_file = suite_file
        self.out_label = out_label
        self.on_match = on_match

    def run(self) -> EvalRunResult:
        self.spec.validate_for_run()
        decision = self._gate().evaluate(needs_real=self.spec.is_real)
        self.spec.validate_for_real()
        budget = SuiteBudget(decision.max_usd_micro)
        matchups = self.spec.expanded_matchups()
        if any(matchup.human == "scripted" for matchup in matchups) and not self.spec.record:
            raise ValueError(
                "the human track needs record = true: override metrics read orders.jsonl"
            )

        started = time.monotonic()
        summaries: list[MatchupSummary] = []
        rows: list[MatchRow] = []
        last_cost = 0
        halted = False
        for matchup in matchups:
            if halted:
                summaries.append(self._summary(matchup, (), stopped_by_budget=True))
                continue
            spent_rows: list[MatchRow] = []
            halted_here = False
            for seed in self.spec.seeds:
                if halted_here:
                    break
                for a_side in self.spec.seats_for(matchup):
                    try:
                        budget.assert_can_start(projected_micro=last_cost)
                    except BudgetExhausted:
                        halted_here = True
                        budget.mark_stopped()
                        break
                    row = self._run_one(matchup, seed, a_side, budget)
                    budget.charge(row.cost_usd_micro)
                    last_cost = row.cost_usd_micro
                    spent_rows.append(row)
                    rows.append(row)
                    if self.on_match is not None:
                        self.on_match(row)
            summaries.append(self._summary(matchup, spent_rows, stopped_by_budget=halted_here))
            halted = halted_here

        meta = SuiteMeta(
            suite_id=self.spec.id,
            scenario=self.spec.scenario,
            seeds=list(self.spec.seeds),
            ticks=self.spec.ticks,
            beachhead_ticks=self.spec.beachhead_ticks,
            swap=self.spec.swap,
            evidence=self.spec.resolved_evidence,
            real=decision.real,
            recorded=self.spec.record,
            human_track="+".join(sorted({matchup.human for matchup in matchups})) or "none",
            speed=self.spec.resolved_speed,
            pacing_ms=self.spec.pacing_ms,
            created_at=utc_now(),
            commit=commit_hint(dict(self.env)),
            duration_wall_seconds=round(time.monotonic() - started, 2),
        )
        report = build_report(
            meta=meta,
            gate=decision,
            budget=budget.summary(),
            matchups=summaries,
            commands=self._commands(decision.real, decision.max_usd),
            notes=self._notes(decision.real, rows),
        )
        return EvalRunResult(report=report, matchups=tuple(summaries), rows=tuple(rows))

    # ---------- 내부 ----------

    def _gate(self) -> RealGate:
        """CLI/환경변수 상한 > 스위트 `[budget] max_usd` 순. 둘 다 없으면 상한 없음."""
        if self.gate.max_usd is not None or self.spec.budget.max_usd is None:
            return self.gate
        return RealGate(
            allow_real=self.gate.allow_real,
            max_usd=self.spec.budget.max_usd,
            allow_source=self.gate.allow_source,
            max_usd_source="suite",
        )

    def _summary(
        self, matchup: MatchupSpec, rows: Sequence[MatchRow], *, stopped_by_budget: bool
    ) -> MatchupSummary:
        return summarize_matchup(
            name=matchup.name,
            rows=rows,
            a_agent=agent_label(matchup.blue),
            b_agent=agent_label(matchup.red),
            human=matchup.human,
            swap=self.spec.swap if matchup.swap is None else matchup.swap,
            stopped_by_budget=stopped_by_budget,
        )

    def _run_one(
        self, matchup: MatchupSpec, seed: int, a_side: Side, budget: SuiteBudget
    ) -> MatchRow:
        match_id = self.spec.match_id_for(matchup, seed, a_side)
        config = self._config(matchup, seed, a_side, match_id, budget)
        runner = MatchRunner(config, artifacts_root=self.runs_root)
        pilot = (
            ScriptedPilot(side=matchup.human_side, at_ticks=matchup.human_at_ticks)
            if matchup.human == "scripted"
            else None
        )
        result = runner.run(on_tick=pilot)
        store = runner.artifacts
        formations = {
            unit_id: formation.formation_id
            for formation in runner.world.formations
            for unit_id in formation.unit_ids
        }
        orders = store.read_orders() if store is not None else ()
        events = store.read_events() if store is not None else ()
        llm_sides = self._llm_sides(config)
        scene_events = [event for event in events if event.get("kind") in SCENE_KINDS]
        scene_events.sort(
            key=lambda event: (
                SCENE_PRIORITY.index(str(event.get("kind")))
                if event.get("kind") in SCENE_PRIORITY
                else len(SCENE_PRIORITY),
                _int_tick(event.get("tick")),
            )
        )
        scenes = [
            {
                "tick": event.get("tick"),
                "kind": event.get("kind"),
                "summary": event.get("summary", ""),
            }
            for event in scene_events[:SCENE_LIMIT]
        ]
        return match_row(
            match_id=match_id,
            matchup=matchup.name,
            seed=seed,
            a_agent=agent_label(matchup.blue),
            b_agent=agent_label(matchup.red),
            a_side=a_side,
            result=result.as_dict(),
            metrics=runner.metrics(),
            orders=orders,
            artifacts=None if store is None else str(store.root),
            human_script=() if pilot is None else pilot.summary,
            scenes=scenes,
            llm_sides=llm_sides,
            formations=formations,
        )

    @staticmethod
    def _llm_sides(config: MatchConfig) -> frozenset[str]:
        """이 매치에서 LLM 어댑터를 쓴 진영. 룰봇 진영의 계상은 모델 호출이 아니다."""
        return frozenset(
            side
            for side, side_spec in config.sides.items()
            if side_spec.commander.adapter == "llm" or side_spec.battalion.adapter == "llm"
        )

    def _config(
        self,
        matchup: MatchupSpec,
        seed: int,
        a_side: Side,
        match_id: str,
        budget: SuiteBudget,
    ) -> MatchConfig:
        """매치 설정. **A는 `a_side` 좌석에 앉는다** — 이게 진영 스왑의 전부다.

        스왑을 기록만 하고 실제로 앉히지 않으면 같은 경기를 두 번 돌리게 되고, 결정론 때문에
        두 결과가 똑같이 나와 "스왑했다"고 잘못 읽힌다.
        """
        blue = matchup.blue if a_side == "BLUE" else matchup.red
        red = matchup.red if a_side == "BLUE" else matchup.blue
        overrides: dict[str, Any] = {}
        if self.spec.beachhead_ticks is not None:
            overrides["beachhead_ticks"] = self.spec.beachhead_ticks
        else:
            overrides["beachhead_ticks"] = min(self.spec.ticks, SCENARIO_BEACHHEAD_TICKS)
        return MatchConfig(
            match_id=match_id,
            scenario=self.spec.scenario,
            seed=seed,
            time_limit_ticks=self.spec.ticks,
            record=self.spec.record,
            speed=self.spec.resolved_speed,
            pacing_ms=self.spec.pacing_ms,
            sides={"BLUE": self._side_spec(blue), "RED": self._side_spec(red)},
            budget=BudgetSpec(
                max_calls_per_side=self.spec.budget.max_calls_per_side,
                max_cost_usd_per_side=self._per_side_cap(budget),
                price_usd_micro_per_1k_in=self.spec.budget.price_usd_micro_per_1k_in,
                price_usd_micro_per_1k_out=self.spec.budget.price_usd_micro_per_1k_out,
                price_usd_micro_per_1k_in_cached=self.spec.budget.price_usd_micro_per_1k_in_cached,
                price_usd_milli_per_1k_in=self.spec.budget.price_usd_milli_per_1k_in,
                price_usd_milli_per_1k_out=self.spec.budget.price_usd_milli_per_1k_out,
                price_usd_milli_per_1k_in_cached=self.spec.budget.price_usd_milli_per_1k_in_cached,
            ),
            **overrides,
        )

    def _side_spec(self, selector: str) -> SideSpec:
        spec = side_spec_for(selector)
        if self.spec.timeout_ms is None or spec.commander.adapter != "llm":
            return spec
        update = {"timeout_ms": self.spec.timeout_ms}
        return spec.model_copy(
            update={
                "commander": spec.commander.model_copy(update=update),
                "battalion": spec.battalion.model_copy(update=update),
            }
        )

    def _per_side_cap(self, budget: SuiteBudget) -> float | None:
        """매치 하나가 스위트 예산을 통째로 먹지 않게 진영 상한을 건다(남은 예산의 절반)."""
        if self.spec.budget.max_cost_usd_per_side is not None:
            return self.spec.budget.max_cost_usd_per_side
        remaining = budget.remaining_micro
        if remaining is None:
            return None
        return round(max(remaining, 1) / 2_000_000, 6)

    def _notes(self, real: bool, rows: Sequence[MatchRow] = ()) -> list[str]:
        notes: list[str] = []
        blind = [row.match_id for row in rows if row.order_validity is None]
        if blind:
            notes.append(
                f"발행된 명령이 없는 매치 {len(blind)}개({', '.join(blind[:3])}"
                f"{' …' if len(blind) > 3 else ''}) — 판단 타임아웃·모델 무응답을 성공으로 세지 "
                "않으려고 `order_validity`를 미측정(-)으로 두었다(AGENTS §6.3)."
            )
        if self.spec.ticks != 27_000:
            notes.append(
                f"틱 상한 {self.spec.ticks:,} — 27,000틱(45분) 표준 경기가 아니다. "
                "짧은 게이트는 상륙 국면이 압축되어 전투 결과가 표준 경기와 다르다."
            )
        if self.spec.needs_real and not real:
            notes.append(
                "LLM 어댑터를 썼지만 `real = false`로 선언된 실행이다 — 스텁/로컬 엔드포인트 "
                "연동 증거이며 모델 성능이 아니다(N-15)."
            )
        if real:
            notes.append(
                "단가는 `[budget]` 단가표(마이크로 USD 정수)로 계산했다. `cost_usd_micro`가 "
                "1e-6 USD 정수라 $1/M보다 싼 모델도 0으로 접히지 않는다(SD-7)."
            )
        return notes

    def _commands(self, real: bool, max_usd: float | None) -> list[str]:
        return report_commands(
            suite_file=self.suite_file, out_dir=self.out_label, real=real, max_usd=max_usd
        )
