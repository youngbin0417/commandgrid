"""모멘트 라우터 — 매 지휘 관측의 2티어(`fast`/`deep`) 결정 (설계 §8, N-22, P4-4).

이 모듈은 **순수 함수**다: `RouterContext` → `TierPlan`. 클록·난수·네트워크·환경변수를 읽지
않는다(import 계약이 막는다). 그래서 같은 컨텍스트는 언제나 같은 티어를 내고, 라우팅 결정은
같은 시드 두 판에서 재현된다.

무엇을 정하는가

- **긴급도**: 상태 변화(통신 두절·보급로 손상·목표 상실·근접 접촉·무명령·의도 노후화·직전 기각)를
  정수 가중합으로 접는다(§8.3 표). 가중치와 임계값이 **학습 대상**이다(§10.4 M-4).
- **데드라인 여유**: `margin[t] = deadline_ms - prior_p95_ms[t] - safety_ms`. 사전은 경기 시작에
  동결된다(I-3). 여유가 `min_margin_ms` 미만인 티어는 후보에서 빠진다.
- **예산 가드**: 잔여 예산(µUSD)이 `deep` 호출 추정 비용보다 적으면 `deep`을 후보에서 뺀다.
- **선택 순서**(§8.3): 후보 없음 → `none`(`no_tier_fits`). 긴급하면 `deep`(`deep_urgency`),
  연속 타임아웃이 임계를 넘으면 `deep`(`escalate_after_timeout`), 아니면 가장 싼 후보
  (`fast_prior_fits`). 예산 때문에 `deep`을 못 올렸으면 사유를 `budget_guard`로 남긴다 —
  "긴급했는데 안 올렸다"는 사실을 숨기지 않는다.
- **진동 방지**: 최근 두 번이 `deep`이고 긴급도가 임계보다 1 낮은 정도면 `deep`을 유지한다.
  임계 바로 아래에서 두 티어를 오가는 것은 판단이 아니라 잡음이다.

`fixed:<tier>` 대조군(`policy="fixed"`)도 같은 가드(허용·여유·예산)를 지난다. 대조군이 데드라인을
어기는 것을 "고정"이라고 부르지는 않는다.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Literal

#: 티어 이름. 모델 이름은 설정에만 있고 여기에는 없다(D-4).
Tier = Literal["fast", "deep"]
#: 실제로 부른 티어 또는 부르지 않았음(`none`).
ChosenTier = Literal["fast", "deep", "none"]
#: 결정 사유(부록 A `[routing]`·설계 §8.2). 코드가 늘면 여기와 SPEC 표를 함께 고친다.
PlanReason = Literal[
    "fast_prior_fits",
    "deep_urgency",
    "budget_guard",
    "no_tier_fits",
    "escalate_after_timeout",
    "prompt_over_cap",
    "fixed",
]
#: 정책 이름. `deadline_first`가 기본이고 `fixed`는 대조군이다.
Policy = Literal["deadline_first", "fixed"]
#: 긴급도 기여 항(§8.3).
UrgencyTerm = Literal[
    "comms_severed",
    "msr_degraded",
    "objective_lost",
    "contact_within_3",
    "no_orders_last_2",
    "intent_age_over_450",
    "operator_override_last",
]
#: 티어 순서 — 비용이 싼 쪽부터. 동률일 때 이 순서가 이긴다(결정론).
TIER_ORDER: Final[tuple[Tier, ...]] = ("fast", "deep")
#: 진동 방지에 쓰는 최근 선택 수와 완화 폭(§8.1 `tier_history`).
HYSTERESIS_PICKS: Final[int] = 2
HYSTERESIS_DELTA: Final[int] = 1
#: 의도 노후화 임계(45초 = 450틱, §8.3).
INTENT_AGE_LIMIT_TICKS: Final[int] = 450
#: 근접 접촉 거리(섹터, Chebyshev).
CONTACT_CLOSE_SECTORS: Final[int] = 3
#: 목표 상실 "최근"의 창(300틱 = 30초, §8.3).
OBJECTIVE_LOST_WINDOW_TICKS: Final[int] = 300
#: 접촉이 없을 때의 거리 센티널(맵보다 큰 값).
NO_CONTACT_DISTANCE: Final[int] = 1_000


@dataclass(frozen=True)
class UrgencyWeights:
    """긴급도 가중치(§8.3). 학습 대상이지만 P4-4는 동결값으로 시작한다(§10.4 M-4)."""

    comms_severed: int = 3
    msr_degraded: int = 3
    objective_lost: int = 3
    contact_within_3: int = 2
    no_orders_last_2: int = 1
    intent_age_over_450: int = 1
    operator_override_last: int = 1

    def weight(self, term: str) -> int:
        """항 이름 → 가중치. 모르는 항은 0이다(새 항이 조용히 점수를 올리지 않게)."""
        return int(getattr(self, term, 0))


@dataclass(frozen=True)
class UrgencySignals:
    """긴급도 판정에 필요한 **사실**만 담는다. 전부 불리언·정수다(I-4).

    스냅샷(자기 진영 시야)과 세션 상태에서 하네스가 만든다. 적의 실제 상태는 들어오지 않는다 —
    접촉 거리는 **본 것**의 위치일 뿐이다(§9.5).
    """

    comms_severed: bool = False
    msr_degraded: bool = False
    objective_lost: bool = False
    #: 가장 가까운 접촉까지의 Chebyshev 섹터 거리. 접촉이 없으면 `NO_CONTACT_DISTANCE`.
    contact_distance: int = NO_CONTACT_DISTANCE
    #: 최근 두 관측의 유효 명령 수(오래된 것, 최신).
    orders_last_2: tuple[int, int] = (1, 1)
    intent_age_ticks: int = 0
    operator_override_last: bool = False

    @property
    def no_orders_last_2(self) -> bool:
        return self.orders_last_2[0] <= 0 and self.orders_last_2[1] <= 0

    @property
    def contact_within_3(self) -> bool:
        return self.contact_distance <= CONTACT_CLOSE_SECTORS

    @property
    def intent_age_over_450(self) -> bool:
        return self.intent_age_ticks > INTENT_AGE_LIMIT_TICKS


def urgency_terms(
    signals: UrgencySignals, *, weights: UrgencyWeights = UrgencyWeights()
) -> tuple[UrgencyTerm, ...]:
    """발동한 항을 **고정 순서**로 돌려준다(로그·행이 결정론이 되게)."""
    fired: list[UrgencyTerm] = []
    if signals.comms_severed:
        fired.append("comms_severed")
    if signals.msr_degraded:
        fired.append("msr_degraded")
    if signals.objective_lost:
        fired.append("objective_lost")
    if signals.contact_within_3:
        fired.append("contact_within_3")
    if signals.no_orders_last_2:
        fired.append("no_orders_last_2")
    if signals.intent_age_over_450:
        fired.append("intent_age_over_450")
    if signals.operator_override_last:
        fired.append("operator_override_last")
    return tuple(term for term in fired if weights.weight(term) != 0)


def urgency_score(
    terms: tuple[UrgencyTerm, ...], *, weights: UrgencyWeights = UrgencyWeights()
) -> int:
    """항 목록 → 긴급도 점수(정수). 합의 순서는 무관하지만 입력은 고정 순서다."""
    return sum(weights.weight(term) for term in terms)


@dataclass(frozen=True)
class RouterContext:
    """라우터 입력(§8.1). 문자열은 열거형 라벨(티어·사유·좌석 id)뿐이고 자유 텍스트는 없다."""

    seat_id: str
    role: str
    tick: int
    deadline_ms: int
    #: 이 좌석이 허용한 티어(부록 A `tiers`). 비어 있으면 라우터는 호출되지 않는다.
    allowed_tiers: tuple[Tier, ...] = TIER_ORDER
    #: 티어별 지연 사전(ms). 경기 시작에 동결된다(§8.4).
    prior_p95_ms: Mapping[Tier, int] = field(default_factory=dict)
    #: 티어별 호출 추정 비용(µUSD). 예산 가드에 쓴다.
    cost_estimate_micro: Mapping[Tier, int] = field(default_factory=dict)
    #: 티어별 호출 타임아웃 상한(ms)과 출력 상한(토큰). 실효 데드라인을 넘지 않는다.
    tier_timeout_ms: Mapping[Tier, int] = field(default_factory=dict)
    max_output_tokens: Mapping[Tier, int] = field(default_factory=dict)
    urgency: int = 0
    urgency_terms: tuple[str, ...] = ()
    consecutive_timeouts: int = 0
    #: 잔여 예산(µUSD). `None`은 무제한이다.
    budget_micro_left: int | None = None
    tier_history: tuple[Tier, ...] = ()
    #: 승인 대기 COA 항. 대기 중에는 `deep`로 올리지 않는다(승인 없이 결론을 바꾸지 않는다, §8.1).
    approval_pending: int = 0
    #: L4 — 프롬프트가 상한을 넘겨 호출 자체가 불가한가(§7.4).
    prompt_over_cap: bool = False
    policy: Policy = "deadline_first"
    fixed_tier: Tier = "fast"
    safety_ms: int = 250
    min_margin_ms: int = 150
    deep_min_urgency: int = 3
    escalate_after_timeouts: int = 2

    def prior(self, tier: Tier) -> int:
        return int(self.prior_p95_ms.get(tier, 0))

    def cost(self, tier: Tier) -> int:
        return int(self.cost_estimate_micro.get(tier, 0))

    def margin(self, tier: Tier) -> int:
        """`deadline_ms - prior_p95 - safety_ms`(§8.2).

        음수면 그 티어는 예상 지연이 데드라인을 넘는다 — 후보에서 빠진다.
        """
        return self.deadline_ms - self.prior(tier) - self.safety_ms

    def timeout(self, tier: Tier) -> int:
        limit = int(self.tier_timeout_ms.get(tier, self.deadline_ms))
        return max(0, min(limit, self.deadline_ms))

    def output_tokens(self, tier: Tier) -> int:
        return int(self.max_output_tokens.get(tier, 0))


@dataclass(frozen=True)
class TierPlan:
    """라우터 출력(§8.2). `tier="none"`은 **부르지 않는다**는 결정이다(비용 0)."""

    tier: ChosenTier
    timeout_ms: int
    max_output_tokens: int
    fallback_tier: Tier | None
    reason: PlanReason
    deadline_margin_ms: int
    urgency: int
    urgency_terms: tuple[str, ...] = ()
    #: 행에 그대로 실리는 근거 값(§8.6): 실효 데드라인·사전 p95·안전 여유.
    deadline_ms: int = 0
    prior_p95_ms: int = 0
    safety_ms: int = 0

    @property
    def called(self) -> bool:
        return self.tier != "none"

    @property
    def escalated(self) -> bool:
        """`fast`가 아니라 `deep`으로 올라갔는가(§8.7 `escalate_rate`)."""
        return self.tier == "deep"


def _hold_deep(ctx: RouterContext, order: tuple[Tier, ...]) -> bool:
    """진동 방지 — 최근 두 번 `deep`이고 긴급도가 임계-1 이상이면 유지한다."""
    if ctx.deep_min_urgency - HYSTERESIS_DELTA <= 0:
        return False
    if ctx.urgency < ctx.deep_min_urgency - HYSTERESIS_DELTA:
        return False
    return (
        len(ctx.tier_history) >= HYSTERESIS_PICKS
        and all(tier == "deep" for tier in ctx.tier_history[-HYSTERESIS_PICKS:])
        and "deep" in order
    )


def plan(ctx: RouterContext) -> TierPlan:
    """컨텍스트 → 티어 결정. **순수 함수**이고 모든 분기가 사유를 남긴다(§8.3)."""
    if ctx.prompt_over_cap:
        return _none(ctx, reason="prompt_over_cap", margin=_best(ctx)[0], prior=_best(ctx)[1])
    order = tuple(tier for tier in TIER_ORDER if tier in ctx.allowed_tiers)
    if not order:
        return _none(ctx, reason="no_tier_fits", margin=0)
    feasible = tuple(tier for tier in order if ctx.margin(tier) >= ctx.min_margin_ms)
    if ctx.policy == "fixed":
        fixed = ctx.fixed_tier if ctx.fixed_tier in order else order[0]
        if fixed not in feasible:
            return _none(
                ctx, reason="no_tier_fits", margin=ctx.margin(fixed), prior=ctx.prior(fixed)
            )
        if not _budget_allows(ctx, fixed):
            return _none(
                ctx, reason="budget_guard", margin=ctx.margin(fixed), prior=ctx.prior(fixed)
            )
        return _chosen(ctx, fixed, reason="fixed", fallback=None)
    # 예산 가드 — `deep`이 비싸서 지금은 못 부르는 경우를 따로 센다(§8.3 3).
    budget_blocked_deep = "deep" in feasible and not _budget_allows(ctx, "deep")
    if budget_blocked_deep:
        feasible = tuple(tier for tier in feasible if tier != "deep")
    if not feasible:
        return _none(ctx, reason="no_tier_fits", margin=_best(ctx)[0], prior=_best(ctx)[1])
    deep_ready = "deep" in feasible and ctx.approval_pending <= 0
    if ctx.urgency >= ctx.deep_min_urgency and deep_ready:
        return _chosen(ctx, "deep", reason="deep_urgency", fallback=None)
    if ctx.consecutive_timeouts >= ctx.escalate_after_timeouts and deep_ready:
        return _chosen(ctx, "deep", reason="escalate_after_timeout", fallback=None)
    if ctx.urgency >= ctx.deep_min_urgency and budget_blocked_deep:
        return _chosen(ctx, _cheapest(ctx, feasible), reason="budget_guard", fallback=None)
    if _hold_deep(ctx, feasible):
        return _chosen(ctx, "deep", reason="deep_urgency", fallback=None)
    pick = _cheapest(ctx, feasible)
    fallback: Tier | None = "deep" if pick == "fast" and deep_ready else None
    return _chosen(ctx, pick, reason="fast_prior_fits", fallback=fallback)


def _none(ctx: RouterContext, *, reason: PlanReason, margin: int, prior: int = 0) -> TierPlan:
    """부르지 않는 결정. 여유는 **어디까지 갔는지**를 남긴다(`none`도 사유와 함께 기록된다)."""
    return TierPlan(
        tier="none",
        timeout_ms=0,
        max_output_tokens=0,
        fallback_tier=None,
        reason=reason,
        deadline_margin_ms=margin,
        urgency=ctx.urgency,
        urgency_terms=ctx.urgency_terms,
        deadline_ms=ctx.deadline_ms,
        prior_p95_ms=prior,
        safety_ms=ctx.safety_ms,
    )


def _chosen(
    ctx: RouterContext, tier: Tier, *, reason: PlanReason, fallback: Tier | None
) -> TierPlan:
    return TierPlan(
        tier=tier,
        timeout_ms=ctx.timeout(tier),
        max_output_tokens=ctx.output_tokens(tier),
        fallback_tier=fallback,
        reason=reason,
        deadline_margin_ms=ctx.margin(tier),
        urgency=ctx.urgency,
        urgency_terms=ctx.urgency_terms,
        deadline_ms=ctx.deadline_ms,
        prior_p95_ms=ctx.prior(tier),
        safety_ms=ctx.safety_ms,
    )


def _cheapest(ctx: RouterContext, feasible: tuple[Tier, ...]) -> Tier:
    """후보 중 추정 비용이 가장 싼 티어. 동률이면 `TIER_ORDER` 순서(§8.3)."""
    return min(feasible, key=lambda tier: (ctx.cost(tier), TIER_ORDER.index(tier)))


def _budget_allows(ctx: RouterContext, tier: Tier) -> bool:
    if ctx.budget_micro_left is None:
        return True
    return ctx.budget_micro_left >= ctx.cost(tier)


def _best(ctx: RouterContext) -> tuple[int, int]:
    """호출할 수 없을 때 행에 남기는 (여유, 사전 p95) — 후보 중 가장 좋은 값이다."""
    order = [tier for tier in TIER_ORDER if tier in ctx.allowed_tiers]
    if not order:
        return 0, 0
    tier = max(order, key=lambda item: (ctx.margin(item), -TIER_ORDER.index(item)))
    return ctx.margin(tier), ctx.prior(tier)


def plan_from_facts(
    *,
    seat_id: str,
    role: str,
    tick: int,
    deadline_ms: int,
    signals: UrgencySignals,
    allowed_tiers: tuple[Tier, ...] = TIER_ORDER,
    prior_p95_ms: Mapping[Tier, int] | None = None,
    cost_estimate_micro: Mapping[Tier, int] | None = None,
    tier_timeout_ms: Mapping[Tier, int] | None = None,
    max_output_tokens: Mapping[Tier, int] | None = None,
    consecutive_timeouts: int = 0,
    budget_micro_left: int | None = None,
    tier_history: tuple[Tier, ...] = (),
    approval_pending: int = 0,
    prompt_over_cap: bool = False,
    policy: Policy = "deadline_first",
    fixed_tier: Tier = "fast",
    safety_ms: int = 250,
    min_margin_ms: int = 150,
    deep_min_urgency: int = 3,
    escalate_after_timeouts: int = 2,
    weights: UrgencyWeights = UrgencyWeights(),
) -> TierPlan:
    """사실(신호)에서 바로 계획을 낸다 — 하네스가 쓰는 얇은 조립 함수(§8.1 → §8.2)."""
    terms = urgency_terms(signals, weights=weights)
    return plan(
        RouterContext(
            seat_id=seat_id,
            role=role,
            tick=tick,
            deadline_ms=deadline_ms,
            allowed_tiers=allowed_tiers,
            prior_p95_ms=prior_p95_ms or {},
            cost_estimate_micro=cost_estimate_micro or {},
            tier_timeout_ms=tier_timeout_ms or {},
            max_output_tokens=max_output_tokens or {},
            urgency=urgency_score(terms, weights=weights),
            urgency_terms=terms,
            consecutive_timeouts=consecutive_timeouts,
            budget_micro_left=budget_micro_left,
            tier_history=tier_history,
            approval_pending=approval_pending,
            prompt_over_cap=prompt_over_cap,
            policy=policy,
            fixed_tier=fixed_tier,
            safety_ms=safety_ms,
            min_margin_ms=min_margin_ms,
            deep_min_urgency=deep_min_urgency,
            escalate_after_timeouts=escalate_after_timeouts,
        )
    )
