"""작전 평가표 — 점수가 아니라 MOE 벡터 (설계 §11.3, P4-8).

표의 한 줄은 **참가자 하나**이고, 항상 `n`과 CI를 함께 쓴다(AGENTS §6.1). 두 축을 따로 쓴다
(§11.2): `vs_anchor`는 절대 강도(동결 앵커 대비), `vs_field`는 상대 강도(그 시즌의 다른 참가자
평균 대비). 승격 판정은 `vs_anchor`만 본다(G-2) — 자기 대전 성과는 증거가 아니다(C-8).

`mission_success_rate` 옆에 MOE 벡터를 **항상** 같이 쓴다: "이겼지만 전력을 다 태운" 판과
"졌지만 보존한" 판을 구분해야 하기 때문이다. 표는 벽시계 값을 쓰지 않는다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ..metrics import wilson_interval
from .gate import GateReport
from .moe import aggregate
from .season import SeasonResult

#: `table.json` 스키마 이름.
TABLE_SCHEMA: Final[str] = "opeval-table-v1"


@dataclass(frozen=True)
class TableRow:
    """참가자 하나의 줄. `kind`는 `bundle` | `rulebot`(앵커)."""

    participant: str
    kind: str
    side: str
    generation: int | None
    mission_success_rate: float | None
    n: int
    ci_low: float
    ci_high: float
    vs_anchor_pp: float | None
    vs_field_pp: float | None
    moe: dict[str, Any]
    order_validity: float | None
    rationale_coverage: float | None
    credit_mean_milli: float | None
    cost_usd_micro_per_match: int | None
    reject_rate: float | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "participant": self.participant,
            "kind": self.kind,
            "side": self.side,
            "generation": self.generation,
            "mission_success_rate": self.mission_success_rate,
            "n": self.n,
            "ci95": [self.ci_low, self.ci_high],
            "vs_anchor_pp": self.vs_anchor_pp,
            "vs_field_pp": self.vs_field_pp,
            "moe": self.moe,
            "order_validity": self.order_validity,
            "rationale_coverage": self.rationale_coverage,
            "credit_mean_milli": self.credit_mean_milli,
            "cost_usd_micro_per_match": self.cost_usd_micro_per_match,
            "reject_rate": self.reject_rate,
        }


def _mean(values: list[float]) -> float | None:
    return round(sum(values) / len(values), 4) if values else None


def build_table(season: SeasonResult, report: GateReport | None = None) -> dict[str, Any]:
    """시즌 결과 → 평가표(기계). 마지막 rung의 교전을 쓴다 — 표본이 가장 큰 rung이다."""
    final = season.rungs[-1].rows if season.rungs else ()
    rows = list(final)
    entrant_name = season.spec.entrant.bundle
    entrant_rows = rows
    entrant_success = sum(1 for row in rows if row.entrant_success)
    entrant_ci = wilson_interval(entrant_success, len(rows))
    entrant_moe = aggregate([row.entrant_moe for row in entrant_rows])
    entrant = TableRow(
        participant=entrant_name,
        kind="bundle",
        side=season.spec.entrant.side,
        generation=season.entrant.generation,
        mission_success_rate=(round(entrant_success / len(rows), 4) if rows else None),
        n=len(rows),
        ci_low=entrant_ci.low,
        ci_high=entrant_ci.high,
        vs_anchor_pp=None,
        vs_field_pp=None,
        moe=entrant_moe,
        order_validity=(
            round(sum(row.order_validity for row in rows) / len(rows), 4) if rows else None
        ),
        rationale_coverage=(
            None
            if entrant_moe.get("rationale_coverage_milli") is None
            else round(int(entrant_moe["rationale_coverage_milli"]) / 1000, 4)
        ),
        credit_mean_milli=_mean(
            [
                float(row.entrant_credit_mean_milli)
                for row in rows
                if row.entrant_credit_mean_milli is not None
            ]
        ),
        cost_usd_micro_per_match=(
            sum(row.cost_usd_micro for row in rows) // len(rows) if rows else None
        ),
        reject_rate=_mean(
            [row.entrant_reject_rate for row in rows if row.entrant_reject_rate is not None]
        ),
    )
    anchors: list[TableRow] = []
    for anchor in season.spec.anchors:
        anchor_rows = rows
        success = sum(1 for row in anchor_rows if row.anchor_success)
        ci = wilson_interval(success, len(anchor_rows))
        moe = aggregate([row.anchor_moe for row in anchor_rows])
        anchors.append(
            TableRow(
                participant=anchor.label,
                kind="rulebot" if anchor.bundle.startswith("anchor-rulebot") else "bundle",
                side=anchor.side,
                generation=None,
                mission_success_rate=(
                    round(success / len(anchor_rows), 4) if anchor_rows else None
                ),
                n=len(anchor_rows),
                ci_low=ci.low,
                ci_high=ci.high,
                vs_anchor_pp=None,
                vs_field_pp=None,
                moe=moe,
                order_validity=(
                    round(
                        sum(row.anchor_order_validity for row in anchor_rows) / len(anchor_rows), 4
                    )
                    if anchor_rows
                    else None
                ),
                rationale_coverage=(
                    None
                    if moe.get("rationale_coverage_milli") is None
                    else round(int(moe["rationale_coverage_milli"]) / 1000, 4)
                ),
                credit_mean_milli=None,
                cost_usd_micro_per_match=None,
                reject_rate=_mean(
                    [
                        row.anchor_reject_rate
                        for row in anchor_rows
                        if row.anchor_reject_rate is not None
                    ]
                ),
            )
        )
    rates: dict[str, float | None] = {
        entrant.participant: entrant.mission_success_rate,
        **{anchor.participant: anchor.mission_success_rate for anchor in anchors},
    }

    def vs(participant: str) -> tuple[float | None, float | None]:
        """(vs_anchor, vs_field) — 앵커 대비(절대), 다른 참가자 평균 대비(상대)."""
        own = rates.get(participant)
        anchor_rate = anchors[0].mission_success_rate if anchors else None
        to_anchor = (
            None
            if own is None or anchor_rate is None or participant == anchors[0].participant
            else round((own - anchor_rate) * 100, 2)
        )
        others = [
            float(rate) for name, rate in rates.items() if name != participant and rate is not None
        ]
        field = _mean(others)
        to_field = None if own is None or field is None else round((own - field) * 100, 2)
        return to_anchor, to_field

    augmented: list[TableRow] = []
    for row in (entrant, *anchors):
        anchor_pp, field_pp = vs(row.participant)
        augmented.append(
            TableRow(
                **{
                    **row.__dict__,
                    "vs_anchor_pp": anchor_pp,
                    "vs_field_pp": field_pp,
                }
            )
        )
    return {
        "schema": TABLE_SCHEMA,
        "season_id": season.spec.id,
        "scenario": season.spec.scenario,
        "provider_mode": season.spec.provider_mode,
        "evidence": "T0" if season.spec.provider_mode == "fixture" else "T2",
        "ticks": season.spec.ticks,
        "seeds": list(season.spec.seeds),
        "holdout": list(season.spec.holdout),
        "rungs": [rung.n for rung in season.rungs],
        "entrant_generation": season.entrant.generation,
        "bundle_hash": season.entrant.bundle_hash,
        "truncated": season.truncated,
        "rows": [row.as_dict() for row in augmented],
        "gates": None
        if report is None
        else {
            "promotable": report.promotable,
            "failed": [check.gate_id for check in report.failed],
            "not_applicable": [check.gate_id for check in report.not_applicable],
        },
        "notes": list(season.spec.notes),
    }


def render_markdown(table: dict[str, Any]) -> str:
    """`table.md` — 사람이 읽는 작전 평가표(§11.3·§12.3)."""
    mode = table["provider_mode"]
    lines = [
        f"# 작전 평가표 — {table['season_id']}",
        "",
        f"- 시나리오 `{table['scenario']}` · 틱 {table['ticks']:,} · rung {table['rungs']}",
        f"- 진화 시드 {table['seeds']} · held-out {table['holdout']}",
        f"- 증거 `{table['evidence']}` · `provider_mode = {mode}`"
        + (" — **구조 증거다. 모델 성능이 아니다**(I-10)." if mode == "fixture" else ""),
        f"- 참가자 `{table['rows'][0]['participant']}` 세대 g{table['entrant_generation']:03d} "
        f"· `bundle_hash` `{table['bundle_hash']}`",
        "",
        "| 참가자 | 종류 | mission_success_rate | n | 95% CI | vs_anchor | vs_field |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in table["rows"]:
        rate = row["mission_success_rate"]
        rate_text = "-" if rate is None else f"{rate:.3f}"
        lines.append(
            f"| {row['participant']} | {row['kind']} | {rate_text} | {row['n']} | "
            f"{row['ci95'][0]:.3f}~{row['ci95'][1]:.3f} | "
            f"{_pp(row['vs_anchor_pp'])} | {_pp(row['vs_field_pp'])} |"
        )
    lines += [
        "",
        "## MOE 벡터 (단일 점수로 접지 않는다)",
        "",
        "| 참가자 | 목표 달성 | 전력 보존 | 가동률 | 근거 충실도 | 유효율 | 신용(‰) | 비용(µUSD) |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in table["rows"]:
        moe = row["moe"]
        lines.append(
            f"| {row['participant']} | {_num(moe['objective_attainment'])} | "
            f"{_num(moe['force_preservation'])} | {_num(moe['readiness'])} | "
            f"{_num(moe['rationale_coverage_milli'])}‰ | {_num(row['order_validity'])} | "
            f"{_num(row['credit_mean_milli'])} | {_num(row['cost_usd_micro_per_match'])} |"
        )
    gates = table.get("gates")
    if gates is not None:
        lines += [
            "",
            "## 게이트",
            "",
            f"- 승격 가능: **{'예' if gates['promotable'] else '아니오'}**",
            f"- 실패: {', '.join(gates['failed']) or '없음'}",
            f"- 해당 없음: {', '.join(gates['not_applicable']) or '없음'}",
        ]
    if table.get("notes"):
        lines += ["", "## 한계", "", *[f"- {note}" for note in table["notes"]]]
    return "\n".join(lines).strip() + "\n"


def _pp(value: float | None) -> str:
    return "-" if value is None else f"{value:+.2f}pp"


def _num(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def write_table(directory: Path | str, table: dict[str, Any]) -> tuple[Path, Path]:
    """`table.json`·`table.md` 쓰기. 반환은 (json, md) 경로."""
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / "table.json"
    md_path = root / "table.md"
    json_path.write_text(
        json.dumps(table, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    md_path.write_text(render_markdown(table), encoding="utf-8")
    return json_path, md_path


def write_moe(directory: Path | str, season: SeasonResult) -> Path:
    """`moe.json` — 교전별 MOE 벡터와 참가자별 집계(§12.1)."""
    rows = [row for rung in season.rungs for row in rung.rows]
    payload = {
        "schema": "moe-table-v1",
        "season_id": season.spec.id,
        "provider_mode": season.spec.provider_mode,
        "rows": [
            {
                "match_id": row.match_id,
                "rung": row.rung,
                "seed": row.seed,
                "seed_set": row.seed_set,
                "entrant": row.entrant,
                "entrant_side": row.entrant_side,
                "anchor": row.anchor,
                "entrant_moe": row.entrant_moe.as_dict(),
                "anchor_moe": row.anchor_moe.as_dict(),
            }
            for row in rows
        ],
        "aggregate": {
            "entrant": aggregate([row.entrant_moe for row in rows]),
            "anchor": aggregate([row.anchor_moe for row in rows]),
        },
    }
    path = Path(directory) / "moe.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path
