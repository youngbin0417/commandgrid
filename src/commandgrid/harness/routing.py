"""`routing.jsonl` — 결정마다 남는 라우팅·예산 행과 그 요약 (설계 §8.6·§8.7, P4-4).

한 행 = 지휘 관측 1회의 **결정 기록**이다. 티어 선택(`chosen_tier`·`reason`), 여유
(`deadline_margin_ms`), 긴급도(`urgency`·`urgency_terms`), 프롬프트 예산, 결과(`outcome`·`orders`),
비용(µUSD), 조인 키(`order_ids`)를 담는다. `credit.{SIDE}.jsonl`과는
`(side, seat_id, tick, decision_seq)`로, `orders.jsonl`과는 `order_ids`로 이어진다(부록 B).

결정론

- **결정 필드는 벽시계와 무관하다.** 같은 시드 두 판의 `(tick, side, decision_seq, chosen_tier,
  reason, urgency, deadline_margin_ms)`는 같아야 하고, `decisions_digest()`가 그 부분만 해시한다.
- `adapter_latency_ms`·`cost_usd_micro`는 실측값이라 판마다 다르다. 그래서 **파일 전체**의 바이트
  동일성은 계약이 아니고(지연은 측정이다), 결정 필드의 동일성이 계약이다. `credit` 행과 달리 이
  파일에 지연을 싣는 이유는 §8.4의 지연 사전 recalibrate(다음 경기의 `prior_p95_ms`) 때문이다.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Final

from ..agents.league.router import TIER_ORDER
from ..core.ids import Side
from .budget import SIDES
from .credit import percentile_int

#: 행 스키마 이름. `metrics.routing.schema`·`manifest.routing.schema`에 남는다.
ROUTING_SCHEMA: Final[str] = "routing-v1"
#: 결정론 비교에서 빼는 필드 — 실측값(벽시계·비용)이다.
MEASURED_FIELDS: Final[frozenset[str]] = frozenset(
    {"adapter_latency_ms", "cost_usd_micro", "tokens_in", "tokens_out", "cached_tokens_in"}
)


@dataclass(frozen=True)
class RouteInput:
    """러너가 넘기는 결정 1건. 판정(`routed`)까지 끝난 뒤에 만든다 — `order_ids`가 여기서 나온다."""

    match_id: str
    side: Side
    seat_id: str
    role: str
    decision_seq: int
    tick: int
    chosen_tier: str
    reason: str
    deadline_ms: int
    timeout_ms: int
    deadline_margin_ms: int
    urgency: int
    urgency_terms: tuple[str, ...]
    prior_p95_ms: int
    safety_ms: int
    fallback_tier: str | None
    escalated: bool
    policy: str
    outcome: str
    orders: int
    accepted: int
    dropped: int
    retries: int
    adapter_latency_ms: int
    cost_usd_micro: int
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    prompt_tokens: int = 0
    prompt_trims: tuple[str, ...] = ()
    prompt_over_cap: bool = False
    fallback: bool = False
    order_ids: tuple[str, ...] = ()
    #: COA 봉투(P4-6) — 결정 하나의 `coa_id`와 그 모양. 없으면 빈 값이다.
    coa_id: str = ""
    coa_actions: int = 0
    coa_rationale: int = 0
    coa_risk: str = ""
    #: 승인 게이트(§4.4) — 이 결정이 승인을 요구했고, 몇 항을 붙잡았는가.
    approval_required: bool = False
    approval_held: int = 0
    approval_triggers: tuple[str, ...] = ()


@dataclass(frozen=True)
class RouteRecord:
    """`routing.jsonl`의 한 행(설계 §8.6 v0.3 필드 중 P4-4가 아는 몫).

    COA 관련 필드(`coa_id`·`approval_*`)는 P4-6에서 더한다 — 없는 값을 0으로 꾸며내지 않는다.
    """

    match_id: str
    tick: int
    side: Side
    seat_id: str
    role: str
    decision_seq: int
    chosen_tier: str
    fallback_tier: str | None
    policy: str
    deadline_ms: int
    timeout_ms: int
    urgency: int
    urgency_terms: tuple[str, ...]
    prior_p95_ms: int
    safety_ms: int
    deadline_margin_ms: int
    prompt_budget: Mapping[str, Any]
    outcome: str
    reason: str
    escalated: bool
    adapter_latency_ms: int
    orders: int
    accepted: int
    dropped: int
    retries: int
    cost_usd_micro: int
    tokens_in: int
    tokens_out: int
    cached_tokens_in: int
    fallback: bool
    order_ids: tuple[str, ...]
    #: COA·승인(P4-6). `coa_id`는 `coa.{SIDE}.jsonl`·`operator.jsonl`과의 조인 키다(§8.6).
    coa_id: str = ""
    coa_actions: int = 0
    coa_rationale: int = 0
    coa_risk: str = ""
    approval_required: bool = False
    approval_held: int = 0
    approval_triggers: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        """JSONL 한 줄. 키 순서는 `sort_keys`로 고정한다(결정론)."""
        return asdict(self)


def route_record(payload: RouteInput) -> RouteRecord:
    """결정 입력 → 행. 프롬프트 예산은 §7.4 블록 모양 그대로 싣는다."""
    return RouteRecord(
        match_id=payload.match_id,
        tick=payload.tick,
        side=payload.side,
        seat_id=payload.seat_id,
        role=payload.role,
        decision_seq=payload.decision_seq,
        chosen_tier=payload.chosen_tier,
        fallback_tier=payload.fallback_tier,
        policy=payload.policy,
        deadline_ms=payload.deadline_ms,
        timeout_ms=payload.timeout_ms,
        urgency=payload.urgency,
        urgency_terms=tuple(payload.urgency_terms),
        prior_p95_ms=payload.prior_p95_ms,
        safety_ms=payload.safety_ms,
        deadline_margin_ms=payload.deadline_margin_ms,
        prompt_budget={
            "estimated_tokens": payload.prompt_tokens,
            "trims": list(payload.prompt_trims),
            "over_cap": payload.prompt_over_cap,
        },
        outcome=payload.outcome,
        reason=payload.reason,
        escalated=payload.escalated,
        adapter_latency_ms=payload.adapter_latency_ms,
        orders=payload.orders,
        accepted=payload.accepted,
        dropped=payload.dropped,
        retries=payload.retries,
        cost_usd_micro=payload.cost_usd_micro,
        tokens_in=payload.tokens_in,
        tokens_out=payload.tokens_out,
        cached_tokens_in=payload.cached_tokens_in,
        fallback=payload.fallback,
        order_ids=tuple(payload.order_ids),
        coa_id=payload.coa_id,
        coa_actions=payload.coa_actions,
        coa_rationale=payload.coa_rationale,
        coa_risk=payload.coa_risk,
        approval_required=payload.approval_required,
        approval_held=payload.approval_held,
        approval_triggers=tuple(payload.approval_triggers),
    )


class RoutingLedger:
    """한 매치의 라우팅 행 장부 — 기록·파일 본문·결정 다이제스트·`metrics.routing`."""

    def __init__(self, match_id: str) -> None:
        self._match_id = match_id
        self._rows: list[RouteRecord] = []

    @property
    def match_id(self) -> str:
        return self._match_id

    def record(self, payload: RouteInput) -> RouteRecord:
        row = route_record(payload)
        self._rows.append(row)
        return row

    def rows(self, side: Side | None = None) -> tuple[RouteRecord, ...]:
        if side is None:
            return tuple(self._rows)
        return tuple(row for row in self._rows if row.side == side)

    def jsonl(self) -> str:
        lines = [
            json.dumps(row.as_dict(), ensure_ascii=False, sort_keys=True) for row in self._rows
        ]
        return "".join(line + "\n" for line in lines)

    def decision_digest(self) -> str:
        """결정 필드만의 sha256 — 같은 시드 두 판이 **같은 라우팅 결정**을 냈는지 본다."""
        lines: list[str] = []
        for row in self._rows:
            data = {
                key: value for key, value in row.as_dict().items() if key not in MEASURED_FIELDS
            }
            lines.append(json.dumps(data, ensure_ascii=False, sort_keys=True))
        return hashlib.sha256("".join(line + "\n" for line in lines).encode("utf-8")).hexdigest()

    def summary(self) -> dict[str, Any]:
        """`metrics.routing`(§8.7). 빈 표본은 0이 아니라 `None`으로 남긴다(모의 성공 금지)."""
        rows = self._rows
        by_tier: dict[str, int] = {tier: 0 for tier in TIER_ORDER}
        by_tier["none"] = 0
        by_reason: dict[str, int] = {}
        timeouts_by_tier: dict[str, int] = {tier: 0 for tier in TIER_ORDER}
        margins = [row.deadline_margin_ms for row in rows if row.chosen_tier != "none"]
        urgencies = [row.urgency for row in rows]
        costs_by_tier: dict[str, list[int]] = {tier: [] for tier in TIER_ORDER}
        latencies: dict[str, list[int]] = {tier: [] for tier in TIER_ORDER}
        per_side: dict[str, dict[str, Any]] = {}
        escalate = 0
        for row in rows:
            by_tier[row.chosen_tier] = by_tier.get(row.chosen_tier, 0) + 1
            by_reason[row.reason] = by_reason.get(row.reason, 0) + 1
            if row.escalated:
                escalate += 1
            if row.chosen_tier in TIER_ORDER:
                costs_by_tier[row.chosen_tier].append(row.cost_usd_micro)
                latencies[row.chosen_tier].append(row.adapter_latency_ms)
                if row.outcome == "TIMEOUT":
                    timeouts_by_tier[row.chosen_tier] = timeouts_by_tier.get(row.chosen_tier, 0) + 1
        for side in SIDES:
            side_rows = [row for row in rows if row.side == side]
            side_tiers = {tier: 0 for tier in (*TIER_ORDER, "none")}
            for row in side_rows:
                side_tiers[row.chosen_tier] = side_tiers.get(row.chosen_tier, 0) + 1
            per_side[side] = {
                "decisions": len(side_rows),
                "model_tier_used": side_tiers,
                "deadline_margin_ms": _percentiles(
                    [row.deadline_margin_ms for row in side_rows if row.chosen_tier != "none"]
                ),
            }
        calls = sum(by_tier[tier] for tier in TIER_ORDER)
        total_cost = sum(row.cost_usd_micro for row in rows)
        measured = {
            tier: (percentile_int(latencies[tier], 95) if latencies[tier] else None)
            for tier in TIER_ORDER
        }
        return {
            "schema": ROUTING_SCHEMA,
            "policy": rows[0].policy if rows else None,
            "decisions": len(rows),
            "calls": calls,
            "model_tier_used": by_tier,
            "tier_ratio_milli": {
                tier: (by_tier[tier] * 1000 // calls if calls else 0) for tier in TIER_ORDER
            },
            "tier_entropy_milli": _entropy_milli([by_tier[tier] for tier in TIER_ORDER], calls),
            "reason": dict(sorted(by_reason.items())),
            "escalate_rate": round(escalate / len(rows), 4) if rows else None,
            "no_tier_fits": by_reason.get("no_tier_fits", 0),
            "no_tier_fits_rate": (
                round(by_reason.get("no_tier_fits", 0) / len(rows), 4) if rows else None
            ),
            "prompt_over_cap": by_reason.get("prompt_over_cap", 0),
            "prompt_over_cap_rate": (
                round(by_reason.get("prompt_over_cap", 0) / len(rows), 4) if rows else None
            ),
            "deadline_margin_ms": _percentiles(margins),
            "urgency": _percentiles(urgencies),
            "timeout_by_tier": timeouts_by_tier,
            "cost_usd_micro_by_tier": {tier: sum(costs_by_tier[tier]) for tier in TIER_ORDER},
            "cost_per_decision_usd_micro": {
                tier: (sum(costs_by_tier[tier]) // len(costs_by_tier[tier]))
                if costs_by_tier[tier]
                else None
                for tier in TIER_ORDER
            },
            "cost_usd_micro_total": total_cost,
            "measured_p95_latency_ms": measured,
            "saved_vs_fixed_deep": _savings(costs_by_tier),
            "by_side": per_side,
            "digest": self.decision_digest(),
        }


def _percentiles(values: Sequence[int]) -> dict[str, Any]:
    return {
        "p50": percentile_int(values, 50) if values else None,
        "p95": percentile_int(values, 95) if values else None,
        "samples": len(values),
    }


def _entropy_milli(counts: Sequence[int], total: int) -> int | None:
    """티어 분포의 정규화 엔트로피(‰). 한 티어로만 수렴하면 0이다(§8.7)."""
    if total <= 0:
        return None
    # 정수만으로 `-Σ p log2 p / log2 k`를 재는 대신, 분포가 한쪽으로 몰렸는지를 ‰로 접는다:
    # 두 티어의 비율 중 작은 쪽 x 2 (균등 = 1000, 단일 티어 = 0).
    if len(counts) < 2:
        return 0
    smallest = min(counts)
    return min(1000, smallest * 2000 // total)


def _savings(costs_by_tier: Mapping[str, list[int]]) -> dict[str, Any]:
    """`fast`를 골라 아낀 비용 — **두 티어가 모두 측정됐을 때만** 숫자를 낸다.

    `deep` 표본이 없으면 절감을 주장하지 않는다(0으로 꾸미면 "항상 fast"가 절감처럼 보인다).
    """
    fast = costs_by_tier.get("fast", [])
    deep = costs_by_tier.get("deep", [])
    if not fast or not deep:
        return {
            "usd_micro": None,
            "basis": "unavailable",
            "note": "both tiers must be sampled before claiming savings",
        }
    fast_avg = sum(fast) // len(fast)
    deep_avg = sum(deep) // len(deep)
    return {
        "usd_micro": (deep_avg - fast_avg) * len(fast),
        "basis": "measured",
        "note": f"fast n={len(fast)} avg={fast_avg} vs deep n={len(deep)} avg={deep_avg} µUSD",
    }
