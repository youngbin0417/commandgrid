"""Evals 리포트 — `report.json`·`report.md` (SPEC §8.4).

리포트는 **주장과 증거를 분리**한다. 1절 요약은 조건(n·시드·스왑·모델·게이트)을 먼저 말하고,
2절은 §8.2 표를 숫자로 채우며, 4절은 이 리포트가 말할 수 **없는** 것을 적는다. 측정하지 않은
지표는 0이 아니라 `-`(미측정)로 둔다(AGENTS §6.3).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..core.ids import PROTOCOL_VERSION
from .gate import BudgetSummary, GateDecision
from .matrix import Evidence
from .metrics import (
    UNMEASURED_NOTES,
    MatchRow,
    MatchupSummary,
    Stat,
    WilsonInterval,
    summarize,
    wilson_interval,
)

REPORT_JSON: str = "report.json"
REPORT_MARKDOWN: str = "report.md"
SCENE_LIMIT: int = 3
DASH: str = "-"


class SuiteMeta(BaseModel):
    """이 리포트가 어떤 조건에서 나왔는가. 조건 없는 비율은 쓰지 않는다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    suite_id: str
    scenario: str
    seeds: list[int]
    ticks: int
    beachhead_ticks: int | None = None
    swap: bool = True
    evidence: Evidence = "T0"
    real: bool = False
    recorded: bool = True
    human_track: str = "none"
    speed: float = 0.0
    pacing_ms: int = 100
    protocol_version: int = PROTOCOL_VERSION
    created_at: str = ""
    commit: str | None = None
    duration_wall_seconds: float = 0.0

    @property
    def n_seeds(self) -> int:
        return len(self.seeds)

    @property
    def seed_range(self) -> str:
        if not self.seeds:
            return DASH
        return f"{self.seeds[0]}-{self.seeds[-1]}"


class StandingRow(BaseModel):
    """에이전트별 성적표(토너먼트·매치업 모두에서 쓴다)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    agent: str
    matches: int = 0
    wins: int = 0
    draws: int = 0
    losses: int = 0
    win_rate: float = 0.0
    win_rate_ci: WilsonInterval = Field(
        default_factory=lambda: WilsonInterval(low=0.0, high=1.0, n=0)
    )
    order_validity: Stat = Field(default_factory=lambda: Stat(n=0))
    tokens_in: int = 0
    tokens_out: int = 0
    cache_hit_ratio: float = 0.0
    model_latency_ms_avg: float = 0.0
    cost_usd_micro: int = 0
    cost_usd_milli: int = 0
    orders_dropped: int = 0
    retries: int = 0

    @property
    def cost_usd(self) -> float:
        return round(self.cost_usd_micro / 1_000_000, 6)


class SuiteReport(BaseModel):
    """`evals/report.json`의 전부. `report.md`는 이 모델의 렌더다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    meta: SuiteMeta
    gate: GateDecision
    budget: BudgetSummary
    matchups: list[MatchupSummary]
    standings: list[StandingRow]
    notes: list[str]
    commands: list[str]


def _ci_text(interval: WilsonInterval) -> str:
    return f"{interval.low:.2f}-{interval.high:.2f}"


def _rate(value: float, interval: WilsonInterval, n: int) -> str:
    return DASH if n == 0 else f"{value:.2f} ({_ci_text(interval)})"


def _stat(value: Stat, ndigits: int = 2) -> str:
    return DASH if value.mean is None else f"{value.mean:.{ndigits}f}"


def _usd(milli: int) -> str:
    return f"{milli / 1000:.4f}"


def _percent(value: float, ndigits: int = 3) -> str:
    return f"{value:.{ndigits}f}"


def build_standings(matchups: Sequence[MatchupSummary]) -> list[StandingRow]:
    """매치업 행들에서 에이전트별 성적을 접는다. 토큰·비용은 **좌석별 소비로 귀속**한다.

    **자기 대전(같은 에이전트가 양 좌석)은 뺀다.** 그 승률은 0.5가 측정값이 아니라 좌석 정의다
    — 비교표에 넣으면 "무승부 50%"처럼 읽힌다. 좌석 편향은 매치업 절의 좌석 승률로 본다.
    """
    totals: dict[str, dict[str, float]] = {}
    validity: dict[str, list[float]] = {}
    latency: dict[str, float] = {}
    calls: dict[str, int] = {}
    for summary in matchups:
        if summary.self_play:
            continue
        for row in summary.matches:
            for side in ("BLUE", "RED"):
                agent = row.agent_on(side)
                bucket = totals.setdefault(
                    agent,
                    {
                        "matches": 0,
                        "wins": 0,
                        "draws": 0,
                        "tokens_in": 0,
                        "tokens_out": 0,
                        "cached": 0,
                        "cost": 0,
                        "dropped": 0,
                        "retries": 0,
                    },
                )
                bucket["matches"] += 1
                if row.order_validity is not None:
                    validity.setdefault(agent, []).append(row.order_validity)
                if row.winner_side is None:
                    bucket["draws"] += 1
                elif row.winner_side == side:
                    bucket["wins"] += 1
                usage = row.llm.get(side)
                if usage is None:
                    continue
                bucket["tokens_in"] += usage.tokens_in
                bucket["tokens_out"] += usage.tokens_out
                bucket["cached"] += usage.cached_tokens_in
                bucket["cost"] += usage.cost_usd_micro
                bucket["dropped"] += usage.orders_dropped
                bucket["retries"] += usage.retries
                latency[agent] = latency.get(agent, 0.0) + usage.model_latency_ms_avg * usage.calls
                calls[agent] = calls.get(agent, 0) + usage.calls
    standings: list[StandingRow] = []
    for agent in sorted(totals):
        bucket = totals[agent]
        matches = int(bucket["matches"])
        wins = int(bucket["wins"])
        draws = int(bucket["draws"])
        tokens_in = int(bucket["tokens_in"])
        standings.append(
            StandingRow(
                agent=agent,
                matches=matches,
                wins=wins,
                draws=draws,
                losses=matches - wins - draws,
                win_rate=round((wins + 0.5 * draws) / matches, 4) if matches else 0.0,
                win_rate_ci=wilson_interval(wins + 0.5 * draws, matches),
                order_validity=summarize(validity.get(agent, [])),
                tokens_in=tokens_in,
                tokens_out=int(bucket["tokens_out"]),
                cache_hit_ratio=round(int(bucket["cached"]) / tokens_in, 4) if tokens_in else 0.0,
                model_latency_ms_avg=(
                    round(latency.get(agent, 0.0) / calls[agent], 1) if calls.get(agent) else 0.0
                ),
                cost_usd_micro=int(bucket["cost"]),
                cost_usd_milli=int(bucket["cost"]) // 1000,
                orders_dropped=int(bucket["dropped"]),
                retries=int(bucket["retries"]),
            )
        )
    return standings


def build_report(
    *,
    meta: SuiteMeta,
    gate: GateDecision,
    budget: BudgetSummary,
    matchups: Sequence[MatchupSummary],
    commands: Sequence[str] = (),
    notes: Sequence[str] = (),
) -> SuiteReport:
    """매치업 요약 → 리포트. 미측정 지표 안내와 조건 안내를 여기서 붙인다."""
    collected = list(notes)
    collected.extend(UNMEASURED_NOTES)
    if any(summary.self_play for summary in matchups):
        collected.append(
            "자기 대전(같은 에이전트 vs 자기 자신)은 표준 비교표에서 뺐다 — 승률 0.5는 측정값이 "
            "아니라 좌석 정의다. 대신 매치업 절의 **좌석 승률**을 읽는다(좌석 편향 기준선)."
        )
    if any(summary.tokens_in or summary.calls for summary in matchups):
        if meta.evidence == "T0":
            collected.append(
                "이 스위트에는 LLM 어댑터가 있지만 **모델 성능 주장이 아니다**: 스텁/로컬 "
                "엔드포인트 연동(T0)이거나 `real = false`로 선언된 실행이다(N-15)."
            )
        else:
            collected.append(
                "`[T2]` - 실 모델 호출로 얻은 수치다. 모델 비결정성 때문에 같은 시드에서도 "
                "승률이 달라진다(4절)."
            )
    if not meta.recorded:
        collected.append(
            "record = false: 명령 로그가 없어 `override_alignment`·`override_support_latency`는 "
            "미측정(-)이다."
        )
    return SuiteReport(
        meta=meta,
        gate=gate,
        budget=budget,
        matchups=list(matchups),
        standings=build_standings(matchups),
        notes=collected,
        commands=list(commands),
    )


def render_markdown(report: SuiteReport) -> str:
    """`report.md` — §8.4의 5절 구조 + 표준 비교표."""
    meta = report.meta
    limit = "-" if report.budget.limit_usd is None else f"{report.budget.limit_usd:.4f} USD"
    beachhead = "시나리오 기본" if meta.beachhead_ticks is None else f"{meta.beachhead_ticks:,}"
    lines: list[str] = [
        f"# Evals 리포트 - {meta.suite_id}",
        "",
        f"> 증거 등급 **`[{meta.evidence}]`** · 프로토콜 v{meta.protocol_version}"
        f" · 생성 {meta.created_at or DASH} · 커밋 `{meta.commit or '미기록'}`",
        "",
        "## 1. 요약",
        "",
        "| 항목 | 값 |",
        "|---|---|",
        f"| 시나리오 | `{meta.scenario}` |",
        f"| 시드 | {meta.seed_range} (n={meta.n_seeds}) |",
        f"| 틱 상한 | {meta.ticks:,} |",
        f"| 상륙 국면(H_HOUR) | {beachhead} |",
        f"| 진영 스왑 | {'예' if meta.swap else '아니오'} |",
        f"| 인간 트랙 | {meta.human_track} |",
        f"| 배속 / 페이싱 | {meta.speed:g} / {meta.pacing_ms} ms |",
        f"| 실 모델 호출 | {'예 (게이트 통과)' if report.gate.real else '아니오'} |",
        f"| 예산 상한 / 지출 | {limit} / {report.budget.spent_usd:.4f} USD |",
        f"| 매치 수 (실제 실행) | {sum(summary.n for summary in report.matchups)} |",
        f"| 벽시계 | {meta.duration_wall_seconds:.1f} 초 |",
        "",
        "### 표준 비교표",
        "",
        "| 에이전트 | 매치 | 승 | 무 | 패 | 승률 (Wilson 95%) | `order_validity` "
        "| 토큰 in | 캐시 히트 | 모델 지연 | 비용 (USD) |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    if not report.standings:
        lines.append("| (자기 대전뿐) | - | - | - | - | 좌석 승률을 본다 | - | - | - | - | - |")
    for standing in report.standings:
        rate = _rate(standing.win_rate, standing.win_rate_ci, standing.matches)
        lines.append(
            f"| `{standing.agent}` | {standing.matches} | {standing.wins} "
            f"| {standing.draws} | {standing.losses} | {rate} "
            f"| {_stat(standing.order_validity, 3)} | {standing.tokens_in:,} "
            f"| {_percent(standing.cache_hit_ratio)} "
            f"| {standing.model_latency_ms_avg:.0f} ms | {standing.cost_usd:.4f} |"
        )
    lines.extend(["", "## 2. 지표", ""])
    for summary in report.matchups:
        lines.extend(_matchup_section(summary))
    lines.extend(["## 3. 장면", ""])
    lines.extend(_scene_section(report))
    lines.extend(
        [
            "",
            "## 4. 한계",
            "",
            "- 이 리포트의 숫자는 **n·시드 범위·좌석 스왑·토큰**을 함께 읽어야 의미가 "
            "있다(AGENTS §6.1).",
            "- 모델은 비결정적이다. 같은 시드에서도 호출 순서·지연이 달라 승률은 표본 오차를 "
            "갖는다.",
        ]
    )
    lines.extend(f"- {note}" for note in report.notes)
    lines.extend(
        [
            "- 밸런스 게이트(P1-8)는 룰봇 n=20에서 통과했다(`evals/balance.json`). 이 스위트의 "
            "짧은 틱 상한은 상륙 국면을 압축하므로 27,000틱 경기와 같은 전투를 재현하지 않는다.",
            "",
            "## 5. 재현",
            "",
            "```bash",
        ]
    )
    lines.extend(report.commands or ["# (명령 미기록)"])
    lines.extend(["```", ""])
    return "\n".join(lines)


def _matchup_section(summary: MatchupSummary) -> list[str]:
    lines: list[str] = [
        f"### `{summary.name}` - `{summary.a_agent}` vs `{summary.b_agent}`",
        "",
        f"- n = {summary.n} · 시드 {_seed_range(summary)}"
        f" · 스왑 {'예' if summary.swap else '아니오'} · 인간 트랙 {summary.human}",
    ]
    if summary.stopped_by_budget:
        lines.append("- **예산 상한으로 조기 중단** - n은 실제로 돈 매치 수다.")
    if summary.n == 0:
        lines.extend(["- 예산 상한 때문에 이 매치업은 실행되지 않았다.", ""])
        return lines
    rate = _rate(summary.a_win_rate, summary.a_win_rate_ci, summary.n)
    lines.append(
        f"- 승: A {summary.a_wins} · B {summary.b_wins} · 무 {summary.draws}"
        f" · 좌석 BLUE {summary.seat_wins.get('BLUE', 0)}"
        f" / RED {summary.seat_wins.get('RED', 0)}"
    )
    if summary.self_play:
        lines.append(
            f"- **자기 대전** — A/B 승률 비교는 무의미하다. 좌석 BLUE 승률 "
            f"{summary.blue_seat_win_rate:.2f}가 이 표의 값어치다(지형·선공 편향)."
        )
    else:
        lines.append(
            f"- `{summary.a_agent}` 승률 **{rate}**"
            f" · BLUE 좌석 승률 {summary.blue_seat_win_rate:.2f}"
        )
    lines.extend(["", "| 지표 | 값 | 정의 |", "|---|---|---|"])
    lines.extend(_metrics_rows(summary))
    lines.extend(
        [
            "",
            "| 매치 | 시드 | A 좌석 | 승자 | 틱 | `order_validity` | 토큰 in | 비용 |",
            "|---|---|---|---|---|---|---|---|",
        ]
    )
    for row in summary.matches:
        tokens = row.llm[row.a_side].tokens_in if row.a_side in row.llm else 0
        validity = DASH if row.order_validity is None else f"{row.order_validity:.3f}"
        lines.append(
            f"| `{row.match_id}` | {row.seed} | {row.a_side} | {row.winner_agent or '무승부'} "
            f"| {row.ticks:,} | {validity} | {tokens:,} | {row.cost_usd:.4f} |"
        )
    if summary.human_orders:
        lines.extend(["", "인간 트랙(대역):", ""])
        for row in summary.matches:
            for attempt in row.human_script:
                reason = f" ({attempt['reason']})" if attempt.get("reason") else ""
                lines.append(
                    f"- `{row.match_id}` 틱 {attempt.get('tick')} · {attempt.get('unit_id')}"
                    f" · {attempt.get('status')}{reason}"
                )
    lines.append("")
    return lines


def _seed_range(summary: MatchupSummary) -> str:
    if not summary.seeds:
        return DASH
    return f"{summary.seeds[0]}-{summary.seeds[-1]}"


def _metrics_rows(summary: MatchupSummary) -> list[str]:
    ticks_min = DASH if summary.ticks.min is None else f"{summary.ticks.min:.0f}"
    ticks_max = DASH if summary.ticks.max is None else f"{summary.ticks.max:.0f}"
    validity_min = (
        DASH if summary.order_validity.min is None else f"{summary.order_validity.min:.3f}"
    )
    latency_p50 = _stat(summary.override_support_latency_ms, 1)
    decision_p95 = summary.decision_latency_ms_p95 or DASH
    model_latency = summary.model_latency_ms_avg or DASH
    # 매치당 비용은 마이크로 단위에서 계산해 6자리로 보여 준다 — 싼 모델의 차이가 0으로 접히지 않게.
    per_match = DASH if not summary.n else f"{summary.cost_usd_micro / summary.n / 1_000_000:.6f}"
    return [
        f"| 평균 종료 틱 | {_stat(summary.ticks, 1)} (min {ticks_min}, max {ticks_max}) "
        "| 매치가 끝난 틱 |",
        f"| `order_validity` | {_stat(summary.order_validity, 3)} (min {validity_min}) "
        "| 수락 / 발행 |",
        f"| `msr_uptime` BLUE / RED "
        f"| {_stat(summary.msr_uptime.get('BLUE', Stat(n=0)), 3)}"
        f" / {_stat(summary.msr_uptime.get('RED', Stat(n=0)), 3)} | 보급선 유지 틱 비율 |",
        f"| `comms_severing_events` | {_stat(summary.comms_severing_events, 1)}/매치 "
        f"(합계 {summary.comms_severing_events.total or 0:.0f}) | 두절 이벤트 수 |",
        f"| `credit.mean_milli` BLUE / RED "
        f"| {_stat(summary.credit_mean_milli.get('BLUE', Stat(n=0)), 0)}"
        f" / {_stat(summary.credit_mean_milli.get('RED', Stat(n=0)), 0)}"
        " | 결정 단위 신용 평균(설계 §9.4, 참고 — 단독 인용 금지) |",
        "| `comms_resilience` | - | 미측정(이벤트에 부대 ID 없음) |",
        "| `friendly_fire_rate` | - | 미측정(엔진에 오사 피해 경로 없음) |",
        f"| 인간 명령 / `override_alignment` | {summary.human_orders} / "
        f"{_stat(summary.override_alignment, 3)} | 지원이 100틱 내 온 개입 비율 |",
        f"| `override_support_latency` p50 | {latency_p50} ms "
        "| 개입→지원 명령(매치별 p50의 평균) |",
        f"| `decision_latency_p95` | {decision_p95} ms | 관측→명령 도착 p95(진영 중 최악) |",
        f"| `model_latency_ms_avg` | {model_latency} ms | 호출당 평균 |",
        f"| 토큰 in / out | {summary.tokens_in:,} / {summary.tokens_out:,} | 진영 합계 |",
        f"| `cache_hit_ratio` | {_percent(summary.cache_hit_ratio)} | cached / tokens_in |",
        f"| `cost_per_match` | {summary.cost_usd:.4f} USD / n={summary.n}"
        f" → {per_match} USD/매치 | 단가표 기준 |",
        f"| 폐기 / 재시도 / 판단 타임아웃 | {summary.orders_dropped} / {summary.retries} / "
        f"{summary.decision_timeouts} | 스키마 위반·재요청·데드라인 초과 |",
    ]


#: §8.4 3절은 "결정적 장면 3개"다. 전투의 인과를 보여 주는 종류부터 고른다.
SCENE_PRIORITY: tuple[str, ...] = (
    "HUMAN_OVERRIDE",
    "OBJECTIVE_CHANGED",
    "PHASE_CHANGED",
    "LOSS",
    "MSR_INTERDICTED",
    "MSR_RESTORED",
    "COMMS_RESTORED",
    "COMMS_SEVERED",
)


def _scene_section(report: SuiteReport) -> list[str]:
    rows: list[MatchRow] = [row for summary in report.matchups for row in summary.matches]
    candidates: list[tuple[int, str, int, MatchRow, dict[str, Any]]] = []
    seen: set[tuple[str, str, int]] = set()
    for row in rows:
        for scene in row.scenes:
            kind = str(scene.get("kind", ""))
            tick = int(scene.get("tick") or 0)
            key = (row.match_id, kind, tick)
            if key in seen:
                continue
            seen.add(key)
            rank = SCENE_PRIORITY.index(kind) if kind in SCENE_PRIORITY else len(SCENE_PRIORITY)
            candidates.append((rank, row.match_id, tick, row, scene))
    candidates.sort(key=lambda item: (item[0], item[1], item[2]))
    lines: list[str] = []
    for _, _, _, row, scene in candidates[:SCENE_LIMIT]:
        lines.append(
            f"- `{row.match_id}` 틱 {scene.get('tick')} · `{scene.get('kind')}`"
            f" · {scene.get('summary', '')}"
            f" → `uv run cg replay serve runs/{row.match_id}`"
        )
    if not lines:
        lines.append("- 기록된 장면 없음(짧은 틱 상한 또는 장면 이벤트 없음).")
    return lines


def write_report(report: SuiteReport, out_dir: Path) -> tuple[Path, Path]:
    """`report.json`(기계)과 `report.md`(사람)을 쓴다. 디렉터리는 만들어 준다."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    json_path = target / REPORT_JSON
    md_path = target / REPORT_MARKDOWN
    payload = json.dumps(
        report.model_dump(mode="json"), ensure_ascii=False, indent=2, sort_keys=True
    )
    json_path.write_text(payload + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(report), encoding="utf-8")
    return json_path, md_path


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def commit_hint(env: dict[str, str] | None = None) -> str | None:
    """CI·로컬이 넘겨 준 커밋(있으면). 여기서 git을 부르지 않는다."""
    source = env or {}
    for name in ("CG_COMMIT", "GITHUB_SHA"):
        value = source.get(name)
        if value:
            return value.strip()[:40]
    return None


def report_commands(
    *, suite_file: str | None, out_dir: str, real: bool, max_usd: float | None
) -> list[str]:
    """재현 명령. 비밀은 여기 들어가지 않는다(환경변수 이름만)."""
    prefix = "CG_ALLOW_REAL=1 " if real else ""
    cap = f"CG_MAX_USD={max_usd:g} " if max_usd is not None else ""
    matrix = f"--matrix {suite_file}" if suite_file else "--blue-agent <A> --red-agent <B>"
    return [
        f"{prefix}{cap}uv run cg eval run {matrix} --out {out_dir}",
        "uv run cg eval compare --a <A> --b <B> --seeds <n> --ticks <T> --out <dir>",
    ]
