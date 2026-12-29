"""승격 게이트 — 고정 앵커 대비 짝 비교 G-1~G-13 (설계 §10.6, P4-8).

게이트는 **후보 세대를 채택할지** 정하는 절차다. 판정은 앵커 대비 절대 임무 성공률이 하고
(C-8), 신용·MOE·오퍼레이터 개입은 **보조 신호**다(§10.9). 그래서 규칙이 셋으로 나뉜다.

| 종류 | 게이트 | 하는 일 |
|---|---|---|
| 구조 | G-1·G-8·G-9·G-12·G-13 | 번들·프롬프트 상한·카탈로그·폴백·앵커 동결 — **위반이면 탈락** |
| 성과 | G-2·G-3·G-5·G-6·G-7 | 앵커 대비 임무 성공률·유효율 바닥·held-out·표본·노이즈 |
| 보조 | G-4·G-10·G-11 | 비용, 오퍼레이터 개입, 근거 품질 |

세 가지를 지킨다.

- **모의 성공 금지**(I-10). 결과는 항상 `provider_mode`와 함께 쓰고, fixture 결과는 구조 증거다.
- **`truncated`면 승격하지 않는다**(§10.6). 예산·조기 종료로 사다리를 다 못 올랐으면 후보의
  성과를 주장할 수 없다.
- **사람 검토 플래그는 탈락이 아니다.** G-10(개입 증가)·전력 보존 악화·신용 회귀는 플래그다 —
  판정은 앵커 임무 성공률이 한다(§10.6 "자동 탈락 사유가 아니다").
- **후보가 지휘했는가**(G-12, #19). 폴백(하네스 안전망) 결정이 절반 이상이면 후보의 성과가
  아니다. 모델을 아예 부르지 않은 후보는 탈락이 아니라 **사람 검토 플래그**다 — 자체 워크플로우로
  결정하는 후보를 막지 않되 승격 전에 눈에 띄게 한다.
- **앵커는 바이트로 동결된다**(G-13, #30). 시즌 시작 시 핀한 앵커 `bundle_hash`와 모든 교전의
  앵커 해시가 같아야 한다 — 라벨 문자열만 같은 다른 번들로 기준선이 조용히 이동하지 않게 한다.

`gate.json`은 벽시계를 쓰지 않는다. 같은 시즌을 두 번 돌리면 같은 바이트·같은 `digest`다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from ..metrics import wilson_interval
from .bundle import Bundle
from .moe import aggregate
from .reflector import PLAYBOOK_SECTIONS
from .season import (
    CONTRACT_LADDER,
    EngagementRow,
    RungResult,
    SeasonResult,
    SeedSet,
    result_hashes,
)

#: `gate.json` 스키마 이름.
GATE_SCHEMA: Final[str] = "gate-v1"

#: 게이트 식별자 — 순서가 출력 순서다(§10.6 표).
GATE_IDS: Final[tuple[str, ...]] = (
    "G-1",
    "G-2",
    "G-3",
    "G-4",
    "G-5",
    "G-6",
    "G-7",
    "G-8",
    "G-9",
    "G-10",
    "G-11",
    "G-12",
    "G-13",
)

GATE_NAMES: Final[Mapping[str, str]] = {
    "G-1": "구조 무결",
    "G-2": "앵커 대비 비열등",
    "G-3": "명령 유효율 바닥",
    "G-4": "비용 상한",
    "G-5": "held-out 시드",
    "G-6": "표본",
    "G-7": "노이즈 규칙",
    "G-8": "상한 준수",
    "G-9": "카탈로그 동일",
    "G-10": "오퍼레이터 개입 상한",
    "G-11": "근거 품질",
    "G-12": "폴백 결정 비율",
    "G-13": "앵커 동결",
}

GateStatus = Literal["pass", "fail", "not_applicable"]

#: G-2·G-5: 앵커 대비 임무 성공률 하락 허용치(퍼센트포인트).
MAX_SUCCESS_DROP_PP: Final[float] = 3.0
#: G-3: 명령 유효율 바닥(P2-1 계약).
MIN_ORDER_VALIDITY: Final[float] = 0.95
#: G-4: 교전당 비용 증가 허용 비율.
MAX_COST_INCREASE_RATIO: Final[float] = 0.20
#: G-7: rung 단일 판정에서 순위로 쓰지 않는 차이(퍼센트포인트).
NOISE_PP: Final[float] = 5.0
#: G-10: 오퍼레이터 개입 증가 허용치(퍼센트포인트).
MAX_OPERATOR_DELTA_PP: Final[float] = 10.0
#: G-11: 근거 충실도 바닥.
MIN_RATIONALE_COVERAGE: Final[float] = 0.95
#: G-12: 후보 진영 결정 중 폴백(하네스 안전망) 결정 비율 상한. **이상이면 탈락**(#19).
MAX_FALLBACK_SHARE: Final[float] = 0.50
#: 신용 보조: 평균 신용 하락이 이 비율을 넘으면 회귀 플래그.
CREDIT_REGRESSION_RATIO: Final[float] = 0.10
#: 신용 보조: 기준선이 0 이하라 상대 비율을 쓸 수 없을 때, 이 절대 하락폭(‰)을 넘으면 플래그.
CREDIT_REGRESSION_FLOOR_MILLI: Final[int] = 50
#: MOE 보조: 전력 보존이 이만큼(‰) 나빠지면 사람 검토 플래그.
MOE_REVIEW_DROP_MILLI: Final[int] = 200


@dataclass(frozen=True)
class GateCheck:
    """게이트 하나의 판정 — 값·문턱·근거를 함께 남긴다(값 없는 통과는 쓰지 않는다)."""

    gate_id: str
    status: GateStatus
    value: Any = None
    threshold: Any = None
    detail: str = ""
    #: 사람이 봐야 하는 플래그(탈락 아님). G-10·MOE·신용 보조가 켠다.
    review: bool = False

    @property
    def name(self) -> str:
        return GATE_NAMES[self.gate_id]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "status": self.status,
            "value": self.value,
            "threshold": self.threshold,
            "detail": self.detail,
            "review": self.review,
        }


def _check(
    gate_id: str,
    *,
    ok: bool | None,
    value: Any,
    threshold: Any,
    detail: str,
    review: bool = False,
) -> GateCheck:
    status: GateStatus = "not_applicable" if ok is None else ("pass" if ok else "fail")
    return GateCheck(
        gate_id=gate_id,
        status=status,
        value=value,
        threshold=threshold,
        detail=detail,
        review=review,
    )


# ---------------------------------------------------------------------------
# 개별 게이트
# ---------------------------------------------------------------------------


def g1_structure(bundle: Bundle, problems: Sequence[str] = ()) -> GateCheck:
    """G-1 — `bundle.toml` 검증·지문·섹션 상한·금지 문자열(부록 A)."""
    checks = {
        "schema": "bundle-v1",
        "bundle_hash": bundle.bundle_hash,
        "problems": list(problems),
        "max_prompt_tokens": bundle.manifest.prompt.max_prompt_tokens,
        "playbook_sections": sorted(PLAYBOOK_SECTIONS),
        "seats": len(bundle.manifest.seat),
    }
    ok = not problems and bool(bundle.bundle_hash)
    return _check(
        "G-1",
        ok=ok,
        value=checks,
        threshold={"problems": 0, "bundle_hash": "non-empty"},
        detail=(
            "bundle validates (부록 A)"
            if ok
            else "bundle validation failed: " + "; ".join(problems)
        ),
    )


def _rows(
    rungs: Sequence[RungResult], seed_set: SeedSet | None = None
) -> tuple[EngagementRow, ...]:
    out: list[EngagementRow] = []
    for rung in rungs:
        out.extend(rung.rows if seed_set is None else rung.rows_for(seed_set))
    return tuple(out)


def _success_stats(rows: Sequence[EngagementRow]) -> dict[str, Any]:
    n = len(rows)
    entrant = sum(1 for row in rows if row.entrant_success)
    anchor = sum(1 for row in rows if row.anchor_success)
    entrant_ci = wilson_interval(entrant, n)
    anchor_ci = wilson_interval(anchor, n)
    entrant_rate = round(entrant / n, 4) if n else 0.0
    anchor_rate = round(anchor / n, 4) if n else 0.0
    return {
        "n": n,
        "entrant_success": entrant,
        "anchor_success": anchor,
        "entrant_rate": entrant_rate,
        "anchor_rate": anchor_rate,
        "drop_pp": round((anchor_rate - entrant_rate) * 100, 2),
        "entrant_ci": entrant_ci.model_dump(mode="json"),
        "anchor_ci": anchor_ci.model_dump(mode="json"),
    }


def g2_noninferiority(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-2 — 앵커 대비 짝 임무 성공률 하락 ≤ 3%p (진화 시드)."""
    stats = _success_stats(rows)
    if stats["n"] == 0:
        return _check(
            "G-2",
            ok=None,
            value=stats,
            threshold=MAX_SUCCESS_DROP_PP,
            detail="no evolution-seed engagements ran",
        )
    ok = stats["drop_pp"] <= MAX_SUCCESS_DROP_PP
    return _check(
        "G-2",
        ok=ok,
        value=stats,
        threshold=MAX_SUCCESS_DROP_PP,
        detail=(
            f"drop {stats['drop_pp']:.2f}pp vs anchor over n={stats['n']} "
            f"(anchor {stats['anchor_rate']:.3f} / entrant {stats['entrant_rate']:.3f})"
        ),
    )


def g3_validity(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-3 — 명령 유효율 바닥 0.95(가장 나쁜 판이 기준)."""
    if not rows:
        return _check(
            "G-3", ok=None, value=None, threshold=MIN_ORDER_VALIDITY, detail="no engagements ran"
        )
    worst = min(row.order_validity for row in rows)
    ok = worst >= MIN_ORDER_VALIDITY
    return _check(
        "G-3",
        ok=ok,
        value={"min": round(worst, 4), "rows": len(rows)},
        threshold=MIN_ORDER_VALIDITY,
        detail=f"worst order_validity {worst:.4f} over {len(rows)} engagements",
    )


def g4_cost(rows: Sequence[EngagementRow], baseline_micro: int | None) -> GateCheck:
    """G-4 — 교전당 비용 증가 ≤ 20%(기준선이 없으면 `not_applicable`)."""
    if not rows:
        return _check(
            "G-4",
            ok=None,
            value=None,
            threshold=MAX_COST_INCREASE_RATIO,
            detail="no engagements ran",
        )
    measured = sum(row.cost_usd_micro for row in rows) // len(rows)
    if baseline_micro is None:
        return _check(
            "G-4",
            ok=None,
            value={"measured_usd_micro": measured, "baseline_usd_micro": None},
            threshold=MAX_COST_INCREASE_RATIO,
            detail="no baseline cost recorded (first season of this bundle)",
        )
    ratio = 0.0 if baseline_micro <= 0 else (measured - baseline_micro) / baseline_micro
    ok = ratio <= MAX_COST_INCREASE_RATIO
    return _check(
        "G-4",
        ok=ok,
        value={
            "measured_usd_micro": measured,
            "baseline_usd_micro": baseline_micro,
            "increase_ratio": round(ratio, 4),
        },
        threshold=MAX_COST_INCREASE_RATIO,
        detail=f"cost per match {measured} µUSD vs baseline {baseline_micro} µUSD",
    )


def g5_holdout(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-5 — held-out 시드에서도 G-2·G-3."""
    stats = _success_stats(rows)
    if stats["n"] == 0:
        return _check(
            "G-5",
            ok=None,
            value=stats,
            threshold=MAX_SUCCESS_DROP_PP,
            detail="no held-out engagements ran",
        )
    validity = min(row.order_validity for row in rows)
    ok = stats["drop_pp"] <= MAX_SUCCESS_DROP_PP and validity >= MIN_ORDER_VALIDITY
    return _check(
        "G-5",
        ok=ok,
        value={**stats, "min_order_validity": round(validity, 4)},
        threshold={"drop_pp": MAX_SUCCESS_DROP_PP, "order_validity": MIN_ORDER_VALIDITY},
        detail=(
            f"held-out drop {stats['drop_pp']:.2f}pp over n={stats['n']}, "
            f"worst validity {validity:.4f}"
        ),
    )


def g6_sample(
    rungs: Sequence[RungResult], *, contract_ladder: Sequence[int] = CONTRACT_LADDER
) -> GateCheck:
    """G-6 — rung 사다리를 계약대로 올랐는가(`5 → 15 → 20`, 짝 시드).

    사다리를 낮춘 시즌(테스트·fixture)은 **통과하지 않는다** — 표본이 계약보다 작으면 성과를
    주장할 수 없다. 낮춘 사실 자체는 `value`에 남는다.
    """
    if not rungs:
        return _check(
            "G-6", ok=None, value=None, threshold=list(contract_ladder), detail="no rung ran"
        )
    executed = tuple(rung.n for rung in rungs)
    final = rungs[-1]
    paired = final.stats("evol").n == final.n * 2 or final.stats("evol").n == final.n
    ok = executed == tuple(contract_ladder) and final.n == contract_ladder[-1] and paired
    return _check(
        "G-6",
        ok=ok,
        value={"rungs": list(executed), "final_n": final.n, "paired": paired},
        threshold=list(contract_ladder),
        detail=(
            f"rungs {list(executed)} (contract {list(contract_ladder)})"
            + ("" if ok else " — sample smaller than the contract: no promotion")
        ),
    )


def g7_noise(rows: Sequence[EngagementRow], *, baseline_micro: int | None = None) -> GateCheck:
    """G-7 — 노이즈 규칙: 5%p 미만 차이는 순위로 쓰지 않고, 최종 Wilson CI가 겹치면 싼 쪽."""
    stats = _success_stats(rows)
    if stats["n"] == 0:
        return _check("G-7", ok=None, value=None, threshold=NOISE_PP, detail="no engagements ran")
    entrant_ci = stats["entrant_ci"]
    anchor_ci = stats["anchor_ci"]
    low = max(float(entrant_ci["low"]), float(anchor_ci["low"]))
    high = min(float(entrant_ci["high"]), float(anchor_ci["high"]))
    overlap = low <= high
    diff_pp = abs(stats["drop_pp"])
    measured = sum(row.cost_usd_micro for row in rows) // max(1, len(rows))
    if not overlap:
        return _check(
            "G-7",
            ok=True,
            value={"ci_overlap": False, "diff_pp": stats["drop_pp"], "cheaper": None},
            threshold={"noise_pp": NOISE_PP, "ci": 0.95},
            detail=(
                f"95% CI apart (entrant {entrant_ci['low']}~{entrant_ci['high']}, "
                f"anchor {anchor_ci['low']}~{anchor_ci['high']}) — decisive"
            ),
        )
    cheaper = baseline_micro is not None and measured < baseline_micro
    if baseline_micro is None:
        return _check(
            "G-7",
            ok=None,
            value={"ci_overlap": True, "diff_pp": stats["drop_pp"], "cheaper": None},
            threshold={"noise_pp": NOISE_PP, "ci": 0.95},
            detail=(
                "rates are indistinguishable and no baseline cost exists to break the tie "
                "— G-2 still judges non-inferiority"
            ),
        )
    ok = cheaper or diff_pp >= NOISE_PP
    detail = (
        f"CI overlap (entrant {entrant_ci['low']}~{entrant_ci['high']}, "
        f"anchor {anchor_ci['low']}~{anchor_ci['high']}), diff {diff_pp:.2f}pp, "
        f"cost {measured} vs {baseline_micro} µUSD"
    )
    if not ok:
        detail += " — indistinguishable and more expensive: not a ranking basis"
    return _check(
        "G-7",
        ok=ok,
        value={
            "ci_overlap": True,
            "diff_pp": stats["drop_pp"],
            "cheaper": cheaper,
            "cost_usd_micro_per_match": measured,
        },
        threshold={"noise_pp": NOISE_PP, "ci": 0.95},
        detail=detail,
    )


def g8_prompt_cap(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-8 — 상한을 넘긴 호출이 한 건도 없어야 한다(`over_cap_actual == 0`)."""
    if not rows:
        return _check("G-8", ok=None, value=None, threshold=0, detail="no engagements ran")
    over = sum(row.over_cap_actual for row in rows)
    peak = max(row.max_prompt_tokens for row in rows)
    ok = over == 0
    return _check(
        "G-8",
        ok=ok,
        value={"over_cap_actual": over, "max_prompt_tokens": peak},
        threshold={"over_cap_actual": 0},
        detail=f"over-cap calls {over}, peak estimated prompt {peak} tokens",
    )


def g9_catalog(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-9 — 후보·앵커 교전의 `ontology_hash`가 전부 같다(카탈로그 학습 금지의 실행 검사)."""
    if not rows:
        return _check("G-9", ok=None, value=None, threshold=1, detail="no engagements ran")
    hashes = sorted({row.ontology_hash for row in rows})
    ok = len(hashes) == 1
    return _check(
        "G-9",
        ok=ok,
        value={"ontology_hashes": hashes, "rows": len(rows)},
        threshold={"distinct": 1},
        detail=f"{len(hashes)} distinct ontology hashes over {len(rows)} engagements",
    )


def g13_anchor_frozen(rows: Sequence[EngagementRow], pins: Mapping[str, str]) -> GateCheck:
    """G-13 — 모든 교전의 앵커 `bundle_hash`가 **시즌 핀**과 같다(C-8 동결, #30).

    앵커는 라벨이 아니라 바이트로 동결돼야 한다. 핀에 없는 앵커, 해시가 기록되지 않은 교전,
    핀과 다른 해시로 기록된 교전은 모두 fail이다 — 값 없는 통과를 쓰지 않는다.
    """
    if not rows:
        return _check("G-13", ok=None, value=None, threshold=0, detail="no engagements ran")
    unpinned = sorted({row.anchor for row in rows if row.anchor not in pins})
    unrecorded = sorted({row.anchor for row in rows if not row.anchor_bundle_hash})
    drifted = sorted(
        {
            f"{row.anchor}: pinned {pins[row.anchor]} != row {row.anchor_bundle_hash}"
            for row in rows
            if row.anchor in pins
            and row.anchor_bundle_hash
            and row.anchor_bundle_hash != pins[row.anchor]
        }
    )
    observed = {
        label: sorted({row.anchor_bundle_hash for row in rows if row.anchor == label})
        for label in sorted({row.anchor for row in rows})
    }
    value = {
        "pins": dict(sorted(pins.items())),
        "observed": observed,
        "unpinned": unpinned,
        "unrecorded": unrecorded,
        "drifted": drifted,
        "rows": len(rows),
    }
    ok = not unpinned and not unrecorded and not drifted
    detail = f"{len(rows)} engagements against {len(pins)} pinned anchor(s)"
    if unpinned:
        detail += f" — unpinned anchor(s): {', '.join(unpinned)}"
    if unrecorded:
        detail += f" — engagements recorded no anchor bundle_hash: {', '.join(unrecorded)}"
    if drifted:
        detail += f" — anchor changed mid-season: {'; '.join(drifted)}"
    return _check("G-13", ok=ok, value=value, threshold={"drifted": 0}, detail=detail)


def g10_operator(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-10 — 앵커 대비 기각·수정 비율 각 +10%p 이하. 넘으면 **사람 검토 플래그**."""
    measured = [row for row in rows if row.approval_enabled]
    if not measured:
        return _check(
            "G-10",
            ok=None,
            value=None,
            threshold=MAX_OPERATOR_DELTA_PP,
            detail="approval was disabled in every engagement — no operator intervention",
        )
    reject_entrant = _mean_of([row.entrant_reject_rate for row in measured])
    reject_anchor = _mean_of([row.anchor_reject_rate for row in measured])
    modify_entrant = _mean_of([row.entrant_modify_rate for row in measured])
    modify_anchor = _mean_of([row.anchor_modify_rate for row in measured])
    if None in {reject_entrant, reject_anchor, modify_entrant, modify_anchor}:
        return _check(
            "G-10",
            ok=None,
            value={"reject": [reject_entrant, reject_anchor]},
            threshold=MAX_OPERATOR_DELTA_PP,
            detail="approval resolved no items — intervention rates are unmeasured",
        )
    assert reject_entrant is not None and reject_anchor is not None
    assert modify_entrant is not None and modify_anchor is not None
    reject_delta = round((reject_entrant - reject_anchor) * 100, 2)
    modify_delta = round((modify_entrant - modify_anchor) * 100, 2)
    review = reject_delta > MAX_OPERATOR_DELTA_PP or modify_delta > MAX_OPERATOR_DELTA_PP
    return _check(
        "G-10",
        ok=True,
        value={
            "reject_delta_pp": reject_delta,
            "modify_delta_pp": modify_delta,
            "reject_rate": {"entrant": reject_entrant, "anchor": reject_anchor},
            "modify_rate": {"entrant": modify_entrant, "anchor": modify_anchor},
        },
        threshold=MAX_OPERATOR_DELTA_PP,
        detail=(
            f"reject {reject_delta:+.2f}pp / modify {modify_delta:+.2f}pp vs anchor"
            + (" — human review flag (§10.6)" if review else "")
        ),
        review=review,
    )


def _mean_of(values: Sequence[float | None]) -> float | None:
    present = [float(value) for value in values if value is not None]
    if not present:
        return None
    return round(sum(present) / len(present), 4)


def g11_rationale(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-11 — `rationale_coverage ≥ 0.95`이고 `rationale_dropped` 0건.

    COA가 한 건도 없는 판(룰봇·승인 꺼짐)은 `not_applicable`이다 — 판단이 없는 판에 "근거가
    충분하다"도 "부족하다"도 붙이지 않는다(I-10).
    """
    coverages = [
        row.entrant_moe.rationale_coverage_milli
        for row in rows
        if row.entrant_moe.rationale_coverage_milli is not None
    ]
    dropped = sum(row.entrant_moe.rationale_dropped for row in rows)
    if not coverages:
        return _check(
            "G-11",
            ok=None,
            value={"rationale_coverage_milli": None, "rationale_dropped": dropped},
            threshold=MIN_RATIONALE_COVERAGE,
            detail="no COA rows: rationale quality is not applicable in this provider mode",
        )
    coverage = sum(coverages) // len(coverages)
    ok = coverage >= round(MIN_RATIONALE_COVERAGE * 1000) and dropped == 0
    return _check(
        "G-11",
        ok=ok,
        value={"rationale_coverage_milli": coverage, "rationale_dropped": dropped},
        threshold={"rationale_coverage": MIN_RATIONALE_COVERAGE, "rationale_dropped": 0},
        detail=f"coverage {coverage}‰, dropped {dropped}",
    )


def g12_fallback_share(rows: Sequence[EngagementRow]) -> GateCheck:
    """G-12 — 후보 진영 결정의 폴백(하네스 안전망) 비율이 50% 미만이어야 한다(#19).

    폴백은 후보의 결정이 아니라 하네스가 대신 낸 것이다(§4.11). 절반 이상이면 이 시즌은 후보의
    성과가 아니다. **모델 호출 0회는 탈락이 아니다** — 자체 워크플로우로 결정하는 후보를 막지
    않고 사람 검토 플래그만 켠다.

    분모는 `credit_mean`과 같은 기준이다 — 워밍업·절단 행은 뺀다(`season.decision_counts`).
    """
    decisions = sum(row.entrant_decisions for row in rows)
    fallback = sum(row.entrant_fallback_decisions for row in rows)
    calls = sum(row.entrant_model_calls for row in rows)
    no_tier_fits = sum(row.entrant_no_tier_fits for row in rows)
    value = {
        "entrant_decisions": decisions,
        "entrant_fallback_decisions": fallback,
        "fallback_share": round(fallback / decisions, 4) if decisions else None,
        "entrant_model_calls": calls,
        "entrant_no_tier_fits": no_tier_fits,
    }
    if decisions == 0:
        return _check(
            "G-12",
            ok=None,
            value=value,
            threshold=MAX_FALLBACK_SHARE,
            detail="no entrant decisions recorded",
        )
    share = fallback / decisions
    ok = share < MAX_FALLBACK_SHARE
    review = ok and calls == 0
    detail = (
        f"fallback {fallback}/{decisions} decisions ({share * 100:.1f}%), "
        f"model calls {calls}, no_tier_fits {no_tier_fits}"
    )
    if not ok:
        detail += " — the harness safety net commanded more than the candidate"
    elif review:
        detail += " — no model call: human review before promotion"
    return _check(
        "G-12",
        ok=ok,
        value=value,
        threshold=MAX_FALLBACK_SHARE,
        detail=detail,
        review=review,
    )


# ---------------------------------------------------------------------------
# 조기 탈락 — rung 하나로 결정나는 계약 위반
# ---------------------------------------------------------------------------


def early_elimination(rung: RungResult) -> str | None:
    """rung 하나에서 **계약 위반**이 나오면 이유를 돌려준다(성과 판정은 사다리 끝에서).

    명령 유효율(G-3)이나 프롬프트 상한(G-8)은 표본을 더 모아도 좋아지지 않는다 — 예산을
    더 쓰지 않고 멈춘다(ASHA식 예산, §10.6). 폴백 비율(G-12)도 같다 — 하네스가 대신 지휘한
    판은 표본을 늘려도 후보의 것이 되지 않는다.
    """
    rows = rung.rows
    validity = g3_validity(rows)
    if validity.status == "fail":
        return f"G-3 order validity {validity.value} below {MIN_ORDER_VALIDITY}"
    cap = g8_prompt_cap(rows)
    if cap.status == "fail":
        return "G-8 prompt cap breached"
    fallback = g12_fallback_share(rows)
    if fallback.status == "fail":
        share = fallback.value["fallback_share"]
        return f"G-12 fallback share {share} at or above {MAX_FALLBACK_SHARE}"
    return None


# ---------------------------------------------------------------------------
# 보고서
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GateReport:
    """`gate.json` — 후보 하나의 승격 판정 전체."""

    bundle_id: str
    candidate: str
    generation: int
    parent_generation: int | None
    season_id: str
    provider_mode: str
    #: 게이트를 돌린 그 번들의 지문 — 승격이 증거를 번들에 묶는 자리다(#27).
    bundle_hash: str
    gates: tuple[GateCheck, ...]
    rungs: tuple[RungResult, ...]
    truncated: bool = False
    stopped_reason: str | None = None
    baseline_cost_micro: int | None = None
    moe: Mapping[str, Any] = field(default_factory=dict)
    credit: Mapping[str, Any] = field(default_factory=dict)
    flags: tuple[str, ...] = ()
    #: 증거를 시즌 실행에 묶는 해시 둘(`season.json`의 스펙·결과 전체) — #38, implicit-contracts §2.
    season_spec_hash: str = ""
    season_result_hash: str = ""

    @property
    def failed(self) -> tuple[GateCheck, ...]:
        return tuple(check for check in self.gates if check.status == "fail")

    def failed_ids(self) -> tuple[str, ...]:
        return tuple(check.gate_id for check in self.failed)

    @property
    def not_applicable(self) -> tuple[GateCheck, ...]:
        return tuple(check for check in self.gates if check.status == "not_applicable")

    @property
    def promotable(self) -> bool:
        """승격 가능 = 실패 0 + 잘리지 않음(§10.6). 사람 검토 플래그는 막지 않는다."""
        return not self.failed and not self.truncated

    def sample(self) -> dict[str, Any]:
        final = self.rungs[-1] if self.rungs else None
        return {
            "n": 0 if final is None else final.n,
            "engagements": 0 if final is None else len(final.rows),
            "rungs": [rung.n for rung in self.rungs],
            "seeds": sorted({row.seed for row in (final.rows if final else ())}),
            "holdout_engagements": 0 if final is None else len(final.rows_for("holdout")),
        }

    def body(self) -> dict[str, Any]:
        final_rows = tuple(self.rungs[-1].rows) if self.rungs else ()
        return {
            "schema": GATE_SCHEMA,
            "bundle_id": self.bundle_id,
            "bundle_hash": self.bundle_hash,
            "candidate": self.candidate,
            "generation": self.generation,
            "parent_generation": self.parent_generation,
            "season_id": self.season_id,
            "season_spec_hash": self.season_spec_hash,
            "season_result_hash": self.season_result_hash,
            "provider_mode": self.provider_mode,
            "gates": {check.gate_id: check.as_dict() for check in self.gates},
            "summary": {
                "passed": sum(1 for check in self.gates if check.status == "pass"),
                "failed": [check.gate_id for check in self.failed],
                "not_applicable": [check.gate_id for check in self.not_applicable],
                "review": [check.gate_id for check in self.gates if check.review],
            },
            "promotable": self.promotable,
            "truncated": self.truncated,
            "stopped_reason": self.stopped_reason,
            "flags": list(self.flags),
            "sample": self.sample(),
            "rungs": [rung.as_dict() for rung in self.rungs],
            "moe": dict(sorted(self.moe.items())),
            "credit": dict(sorted(self.credit.items())),
            "baseline_cost_usd_micro": self.baseline_cost_micro,
            "final_rows_digest": _rows_digest(final_rows),
        }

    def digest(self) -> str:
        canonical = json.dumps(
            self.body(), ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def as_dict(self) -> dict[str, Any]:
        payload = self.body()
        payload["digest"] = self.digest()
        return payload

    def json(self) -> str:
        return json.dumps(self.as_dict(), ensure_ascii=False, indent=2, sort_keys=True) + "\n"

    def write(self, path: Path | str) -> Path:
        file = Path(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(self.json(), encoding="utf-8")
        return file

    def table_lines(self) -> list[str]:
        lines = [
            f"{'gate':5} {'status':14} {'value':44} threshold",
            "-" * 96,
        ]
        for check in self.gates:
            value = json.dumps(check.value, ensure_ascii=False, sort_keys=True, default=str)
            threshold = json.dumps(check.threshold, ensure_ascii=False, sort_keys=True, default=str)
            lines.append(f"{check.gate_id:5} {check.status:14} {value[:44]:44} {threshold[:24]}")
        return lines


def _rows_digest(rows: Sequence[EngagementRow]) -> str:
    canonical = json.dumps(
        [row.as_dict() for row in rows], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class GateVerdict:
    """`gate.json`을 다시 읽은 판정 — 승격이 필요한 만큼만 들고 다니는 요약.

    `bundle_hash`·`candidate`·`bundle_id`·`provider_mode`는 승격이 증거를 **그 후보의 그 번들**에
    묶는 데 쓰고(`archive.promote`, #27), `season_spec_hash`·`season_result_hash`는 증거를
    **그 시즌 실행**에 묶는다(#38 — 재실행·시나리오·시드·앵커 변경이나 해시 필드가 없는 옛 증거는
    `promote`가 거부한다).
    """

    candidate: str
    bundle_id: str
    bundle_hash: str
    season_id: str
    provider_mode: str
    promotable: bool
    failed: tuple[str, ...]
    digest: str
    season_spec_hash: str = ""
    season_result_hash: str = ""

    def failed_ids(self) -> tuple[str, ...]:
        return self.failed

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate,
            "bundle_id": self.bundle_id,
            "bundle_hash": self.bundle_hash,
            "season_id": self.season_id,
            "season_spec_hash": self.season_spec_hash,
            "season_result_hash": self.season_result_hash,
            "provider_mode": self.provider_mode,
            "promotable": self.promotable,
            "failed": list(self.failed),
            "digest": self.digest,
        }


def _body_digest(payload: Mapping[str, Any]) -> str:
    """`digest` 키를 뺀 본문의 해시 — `GateReport.digest()`와 같은 정규화다."""
    body = {key: value for key, value in payload.items() if key != "digest"}
    canonical = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def load_verdict(path: Path | str) -> GateVerdict:
    """저장된 `gate.json` → `GateVerdict`. 없거나 스키마·`digest`가 다르면 `ValueError`.

    `digest`를 다시 계산해 대조한다(#27) — 파일의 `promotable`·`failed`를 그대로 믿으면 손으로 고친
    `gate.json`이 게이트를 통과한 것처럼 보인다. `provider_mode`가 비어 있는 옛 파일도 거부한다.
    """
    file = Path(path)
    if not file.is_file():
        raise FileNotFoundError(f"gate.json not found: {file}")
    payload: dict[str, Any] = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != GATE_SCHEMA:
        raise ValueError(f"not a {GATE_SCHEMA} file: {file}")
    stored = str(payload.get("digest", ""))
    recomputed = _body_digest(payload)
    if not stored or stored != recomputed:
        raise ValueError(
            f"gate.json digest mismatch in {file}: stored {stored or '(none)'!r}, "
            f"recomputed {recomputed!r} — the file was edited after the gate ran"
        )
    summary = payload.get("summary", {})
    failed = summary.get("failed", []) if isinstance(summary, Mapping) else []
    return GateVerdict(
        candidate=str(payload.get("candidate", "")),
        bundle_id=str(payload.get("bundle_id", "")),
        bundle_hash=str(payload.get("bundle_hash", "")),
        season_id=str(payload.get("season_id", "")),
        provider_mode=str(payload.get("provider_mode", "")),
        promotable=bool(payload.get("promotable", False)),
        failed=tuple(str(gate_id) for gate_id in failed),
        digest=stored,
        season_spec_hash=str(payload.get("season_spec_hash") or ""),
        season_result_hash=str(payload.get("season_result_hash") or ""),
    )


def evaluate(
    season: SeasonResult,
    *,
    bundle: Bundle,
    problems: Sequence[str] = (),
    baseline_cost_micro: int | None = None,
) -> GateReport:
    """시즌 결과 → 게이트 판정. 판정 규칙은 이 함수 하나에 모여 있다."""
    rungs = season.rungs
    evol_rows = _rows(rungs, "evol")
    all_rows = _rows(rungs)
    final_rows = tuple(rungs[-1].rows) if rungs else ()
    gates = (
        g1_structure(bundle, problems),
        g2_noninferiority(evol_rows),
        g3_validity(all_rows),
        g4_cost(final_rows, baseline_cost_micro),
        g5_holdout(_rows(rungs, "holdout")),
        g6_sample(rungs),
        g7_noise(final_rows, baseline_micro=baseline_cost_micro),
        g8_prompt_cap(all_rows),
        g9_catalog(all_rows),
        g10_operator(final_rows),
        g11_rationale(final_rows),
        g12_fallback_share(all_rows),
        g13_anchor_frozen(all_rows, season.anchor_pins),
    )
    entrant_moe = aggregate([row.entrant_moe for row in final_rows])
    anchor_moe = aggregate([row.anchor_moe for row in final_rows])
    flags: list[str] = []
    preservation_drop = (
        (anchor_moe.get("force_preservation") or 0) - (entrant_moe.get("force_preservation") or 0)
        if anchor_moe.get("force_preservation") is not None
        and entrant_moe.get("force_preservation") is not None
        else 0
    )
    if isinstance(preservation_drop, int) and preservation_drop > MOE_REVIEW_DROP_MILLI:
        flags.append("moe_force_preservation_drop")
    credit = _credit_block(final_rows)
    if credit.get("regression"):
        flags.append("credit_regression")
    if any(check.review for check in gates):
        flags.append("operator_review")
    parent = bundle.generation - 1 if bundle.generation > 0 else None
    spec_hash, result_hash = result_hashes(season)
    return GateReport(
        bundle_id=bundle.bundle_id,
        candidate=bundle.generation_name,
        generation=bundle.generation,
        parent_generation=parent,
        season_id=season.spec.id,
        provider_mode=season.spec.provider_mode,
        bundle_hash=bundle.bundle_hash,
        gates=gates,
        rungs=rungs,
        truncated=season.truncated,
        stopped_reason=season.stopped_reason,
        baseline_cost_micro=baseline_cost_micro,
        moe={
            "entrant": entrant_moe,
            "anchor": anchor_moe,
            "preservation_drop_milli": preservation_drop,
        },
        credit=credit,
        flags=tuple(sorted(set(flags))),
        season_spec_hash=spec_hash,
        season_result_hash=result_hash,
    )


def _credit_block(rows: Sequence[EngagementRow]) -> dict[str, Any]:
    """신용 보조 — 회귀면 플래그(자동 탈락 아님, §10.6).

    기준선이 양수면 하락 > 10%로 본다. 신용은 0이 중립이고 음수는 국지적 손해인데
    (`CREDIT_MIN=-1000`), 기준선이 0 이하이면 상대 비율이 부호가 뒤집히거나 0으로 나눠져
    판정이 죽는다(#32). 그 구간은 절대 하락폭 > `CREDIT_REGRESSION_FLOOR_MILLI`‰로 본다.
    """
    entrant = [
        float(row.entrant_credit_mean_milli)
        for row in rows
        if row.entrant_credit_mean_milli is not None
    ]
    anchor = [
        float(row.anchor_credit_mean_milli)
        for row in rows
        if row.anchor_credit_mean_milli is not None
    ]
    if not entrant or not anchor:
        return {
            "credit_mean_before": None,
            "credit_mean_after": None,
            "regression": False,
            "basis": "unavailable",
        }
    before = round(sum(anchor) / len(anchor), 2)
    after = round(sum(entrant) / len(entrant), 2)
    if before > 0:
        regression = (before - after) / before > CREDIT_REGRESSION_RATIO
    else:
        regression = before - after > CREDIT_REGRESSION_FLOOR_MILLI
    return {
        "credit_mean_before": before,
        "credit_mean_after": after,
        "regression": regression,
        "basis": "measured",
    }
