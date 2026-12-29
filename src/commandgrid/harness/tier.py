"""티어 설정·조립 — `fast`/`deep` 두 슬롯을 좌석에 묶는다 (설계 §8, 부록 A, P4-4).

결정 자체는 `agents/league/router.py`의 **순수 함수**가 한다(N-22). 이 모듈은 그 함수에 넣을
사실(스냅샷·세션 상태·예산·지연 사전)을 모으고, 설정을 티어별 어댑터로 조립하는 하네스 쪽
배관이다. 여기서 세계를 읽되 판정은 하지 않는다 — 판정은 라우터의 몫이다.

**지연 사전은 경기 시작에 동결**된다(§8.4, I-3). 기본값은 보수적이다: `fast`는 데드라인의 60%,
`deep`은 95%. 그래서 첫 경기는 대개 `fast`로만 돌고, 측정된 p95(`metrics.routing.measured_*`)를
다음 경기의 `routing.prior_p95_ms`로 넘겨 recalibrate한다(R-2).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..agents.league.router import (
    NO_CONTACT_DISTANCE,
    OBJECTIVE_LOST_WINDOW_TICKS,
    TIER_ORDER,
    Policy,
    Tier,
    TierPlan,
    UrgencySignals,
    UrgencyWeights,
    plan_from_facts,
)
from ..core.agents import AgentAdapter, AsyncAgentAdapter
from ..core.ids import TICK_MS, Side
from ..core.snapshot import FogOfWarSnapshot

if TYPE_CHECKING:  # 순환 import 방지 — 스케줄러가 이 모듈을 실행 시점에 쓴다.
    from .scheduler import AgentSlot

Agent = AgentAdapter | AsyncAgentAdapter
#: 상태 코드 → 손상 판정(설계 §8.3 `msr_degraded`). 보급로 `RouteStatus`의 세 값 중 둘이다.
MSR_DEGRADED_STATUSES: tuple[str, ...] = ("DEGRADED", "SEVERED")
#: 티어별 출력 상한 기본값(부록 A: 800토큰).
DEFAULT_MAX_OUTPUT_TOKENS: int = 800
#: 지연 사전 기본 비율(‰ of deadline): fast 60%, deep 95%(§8.4 "보수적 기본값").
DEFAULT_PRIOR_RATIO_MILLI: Mapping[Tier, int] = {"fast": 600, "deep": 950}
#: 티어 환경변수 이름 규격: `CG_BLUE_FAST_LLM_MODEL`(부록 A). 값은 .env에만 있다(N-13).
TIER_ENV_TEMPLATE: str = "CG_{side}_{tier}_LLM_{kind}"


class TierSpec(BaseModel):
    """티어 하나의 모델·호출 스펙(부록 A `[tier.fast]`). 키는 절대 담지 않는다(N-13)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model: str | None = None
    #: 모델 이름을 읽을 환경변수의 **이름**만. 비우면 `CG_{SIDE}_{TIER}_LLM_MODEL`.
    model_env: str | None = None
    base_url_env: str | None = None
    api_key_env: str | None = None
    max_output_tokens: int | None = Field(default=None, ge=64, le=8192)
    temperature: float | None = Field(default=None, ge=0, le=2)
    timeout_ms: int | None = Field(default=None, ge=100, le=120_000)
    structured_mode: Literal["json_object", "none"] | None = None


class UrgencyWeightSpec(BaseModel):
    """긴급도 가중치(§8.3). 기본값은 설계 표 그대로다 — 학습 대상은 P4-7 이후(§10.4 M-4)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    comms_severed: int = Field(default=3, ge=0, le=20)
    msr_degraded: int = Field(default=3, ge=0, le=20)
    objective_lost: int = Field(default=3, ge=0, le=20)
    contact_within_3: int = Field(default=2, ge=0, le=20)
    no_orders_last_2: int = Field(default=1, ge=0, le=20)
    intent_age_over_450: int = Field(default=1, ge=0, le=20)
    operator_override_last: int = Field(default=1, ge=0, le=20)

    def weights(self) -> UrgencyWeights:
        return UrgencyWeights(
            comms_severed=self.comms_severed,
            msr_degraded=self.msr_degraded,
            objective_lost=self.objective_lost,
            contact_within_3=self.contact_within_3,
            no_orders_last_2=self.no_orders_last_2,
            intent_age_over_450=self.intent_age_over_450,
            operator_override_last=self.operator_override_last,
        )


class RoutingSpec(BaseModel):
    """매치 설정 `[routing]`(부록 A). `enabled=false`면 좌석이 단일 티어로 돈다(대조군)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: bool = True
    policy: Policy = "deadline_first"
    #: `policy = "fixed"`일 때 고정할 티어 — `fixed:<tier>` 대조군(§13 P4-4).
    #: 다른 정책에서는 값이 무시된다(#25).
    fixed_tier: Tier = Field(
        default="fast",
        description="policy='fixed'일 때만 적용되는 고정 티어. 다른 policy에서는 무시된다.",
    )
    safety_ms: int = Field(default=250, ge=0, le=5_000)
    #: 음수 여유는 굶는 티어를 통과시킨다 — 유효 여유만 허용한다(#20).
    min_margin_ms: int = Field(default=150, ge=0, le=5_000)
    deep_min_urgency: int = Field(default=3, ge=0, le=50)
    escalate_after_timeouts: int = Field(default=2, ge=1, le=10)
    #: 지연 사전 동결값(ms). 비우면 데드라인 비율(60%/95%)로 보수적으로 잡는다.
    prior_p95_ms: dict[str, int] = Field(default_factory=dict)
    urgency: UrgencyWeightSpec = Field(default_factory=UrgencyWeightSpec)

    def prior_for(self, tier: Tier, deadline_ms: int) -> int:
        """사전 p95 — 명시값이 이기고, 없으면 보수적 비율이다(§8.4)."""
        value = self.prior_p95_ms.get(tier)
        if value is not None:
            return int(value)
        return deadline_ms * DEFAULT_PRIOR_RATIO_MILLI[tier] // 1000


def tier_env_names(side: Side, tier: Tier, kind: str) -> str:
    """티어별 환경변수 이름. `kind`는 `BASE_URL` | `API_KEY` | `MODEL`(부록 A)."""
    return TIER_ENV_TEMPLATE.format(side=side.upper(), tier=tier.upper(), kind=kind)


def tier_deadline_ms(deadline_ms: int, spec: TierSpec | None) -> int:
    """티어 호출 타임아웃 상한 — 좌석 실효 데드라인을 넘지 않는다(§8.2)."""
    if spec is None or spec.timeout_ms is None:
        return deadline_ms
    return max(1, min(spec.timeout_ms, deadline_ms))


def tier_output_tokens(spec: TierSpec | None) -> int:
    return (
        DEFAULT_MAX_OUTPUT_TOKENS
        if spec is None or spec.max_output_tokens is None
        else (spec.max_output_tokens)
    )


@dataclass(frozen=True)
class TierBinding:
    """한 좌석의 두 티어 — 어댑터·사전·비용 추정·스펙. 스케줄러가 이 단위로 분기한다."""

    agents: Mapping[Tier, Agent]
    settings: RoutingSpec
    deadline_ms: int
    prior_p95_ms: Mapping[Tier, int]
    cost_estimate_micro: Mapping[Tier, int]
    timeout_ms: Mapping[Tier, int]
    max_output_tokens: Mapping[Tier, int]

    @property
    def allowed(self) -> tuple[Tier, ...]:
        return tuple(tier for tier in TIER_ORDER if tier in self.agents)

    def summary(self) -> dict[str, Any]:
        """manifest·metrics에 싣는 라우팅 계약 한 덩어리(사람이 읽는 값만)."""
        return {
            "policy": self.settings.policy,
            "fixed_tier": self.settings.fixed_tier,
            "safety_ms": self.settings.safety_ms,
            "min_margin_ms": self.settings.min_margin_ms,
            "deep_min_urgency": self.settings.deep_min_urgency,
            "escalate_after_timeouts": self.settings.escalate_after_timeouts,
            "urgency_weights": self.settings.urgency.model_dump(),
            "deadline_ms": self.deadline_ms,
            "prior_p95_ms": {tier: self.prior_p95_ms[tier] for tier in self.allowed},
            "tier_timeout_ms": {tier: self.timeout_ms[tier] for tier in self.allowed},
            "max_output_tokens": {tier: self.max_output_tokens[tier] for tier in self.allowed},
            "agents": [
                {
                    "tier": tier,
                    "agent_id": self.agents[tier].describe().agent_id,
                    "model": self.agents[tier].describe().model,
                }
                for tier in self.allowed
            ],
        }


def build_tier_binding(
    *,
    agents: Mapping[Tier, Agent],
    settings: RoutingSpec,
    deadline_ms: int,
    specs: Mapping[Tier, TierSpec],
    cost_of: Callable[[Tier, int], int],
) -> TierBinding:
    """어댑터·스펙 → 바인딩. 비용 추정은 호출자가 단가표로 계산해 넘긴다(하네스 소유)."""
    allowed = tuple(tier for tier in TIER_ORDER if tier in agents)
    timeouts = {tier: tier_deadline_ms(deadline_ms, specs.get(tier)) for tier in allowed}
    outputs = {tier: tier_output_tokens(specs.get(tier)) for tier in allowed}
    priors = {tier: settings.prior_for(tier, deadline_ms) for tier in allowed}
    costs = {tier: cost_of(tier, outputs[tier]) for tier in allowed}
    return TierBinding(
        agents=agents,
        settings=settings,
        deadline_ms=deadline_ms,
        prior_p95_ms=priors,
        cost_estimate_micro=costs,
        timeout_ms=timeouts,
        max_output_tokens=outputs,
    )


@dataclass
class SeatTierState:
    """좌석 하나의 라우팅 이력 — 라우터 입력의 세션 몫(§8.1).

    `orders_last_2`는 (오래된 것, 최신) 두 관측의 **유효 명령 수**이고, `tier_history`는 최근
    선택(호출한 티어만)이다. 초기값 `(1, 1)`은 경기 시작의 "무명령" 오판을 막는다.
    """

    consecutive_timeouts: int = 0
    orders_last_2: list[int] = field(default_factory=lambda: [1, 1])
    tier_history: list[Tier] = field(default_factory=list)
    calls: int = 0
    calls_by_tier: dict[str, int] = field(default_factory=dict)

    def note(self, *, tier: Tier | None, orders: int, timed_out: bool) -> None:
        """결정 1건을 이력에 반영한다. `none`(호출 없음)은 티어 이력에 넣지 않는다."""
        self.orders_last_2 = [self.orders_last_2[-1], max(0, orders)]
        self.consecutive_timeouts = self.consecutive_timeouts + 1 if timed_out else 0
        if tier is not None and tier in TIER_ORDER:
            self.tier_history = [*self.tier_history[-4:], tier]
            self.calls += 1
            self.calls_by_tier[tier] = self.calls_by_tier.get(tier, 0) + 1

    @property
    def history(self) -> tuple[Tier, ...]:
        return tuple(self.tier_history)


def _chebyshev(a: tuple[int, int], b: tuple[int, int]) -> int:
    return max(abs(a[0] - b[0]), abs(a[1] - b[1]))


def urgency_signals(
    snapshot: FogOfWarSnapshot,
    state: SeatTierState,
    *,
    operator_override_last: bool = False,
) -> UrgencySignals:
    """스냅샷(자기 진영 시야) + 세션 상태 → 긴급도 사실(§8.3). 상대의 실제 상태는 읽지 않는다.

    `operator_override_last`는 승인 큐가 정한다(P4-6) — 직전 COA가 기각됐다면 판단이 뒤집혔다는
    뜻이므로 더 깊게 본다(§8.3).
    """
    comms_severed = any(unit.comms == "SEVERED" for unit in snapshot.own_units)
    msr_degraded = any(route.status in MSR_DEGRADED_STATUSES for route in snapshot.supply)
    objective_lost = any(
        objective.status == "ENEMY" and objective.held_ticks <= OBJECTIVE_LOST_WINDOW_TICKS
        for objective in snapshot.objectives
    )
    own_sectors = [
        (unit.sector.x, unit.sector.y) for unit in snapshot.own_units if unit.strength > 0
    ]
    distance = NO_CONTACT_DISTANCE
    for contact in snapshot.contacts:
        target = (contact.sector_estimate.x, contact.sector_estimate.y)
        for sector in own_sectors:
            distance = min(distance, _chebyshev(sector, target))
    return UrgencySignals(
        comms_severed=comms_severed,
        msr_degraded=msr_degraded,
        objective_lost=objective_lost,
        contact_distance=distance,
        orders_last_2=(state.orders_last_2[0], state.orders_last_2[1]),
        intent_age_ticks=snapshot.intent_age_ticks,
        operator_override_last=operator_override_last,
    )


def plan_for(
    *,
    slot: AgentSlot,
    binding: TierBinding,
    snapshot: FogOfWarSnapshot,
    state: SeatTierState,
    budget_micro_left: int | None,
    prompt_over_cap: bool = False,
    approval_pending: int = 0,
    operator_override_last: bool = False,
    role: str | None = None,
) -> TierPlan:
    """관측 1회의 티어 결정. 라우터는 순수 함수이고, 여기서는 입력만 모은다(N-22)."""
    signals = urgency_signals(snapshot, state, operator_override_last=operator_override_last)
    return plan_from_facts(
        seat_id=slot.seat_key,
        role=str(slot.role) if role is None else role,
        tick=snapshot.tick,
        deadline_ms=binding.deadline_ms,
        signals=signals,
        allowed_tiers=binding.allowed,
        prior_p95_ms=binding.prior_p95_ms,
        cost_estimate_micro=binding.cost_estimate_micro,
        tier_timeout_ms=binding.timeout_ms,
        max_output_tokens=binding.max_output_tokens,
        consecutive_timeouts=state.consecutive_timeouts,
        budget_micro_left=budget_micro_left,
        tier_history=state.history,
        approval_pending=approval_pending,
        prompt_over_cap=prompt_over_cap,
        policy=binding.settings.policy,
        fixed_tier=binding.settings.fixed_tier,
        safety_ms=binding.settings.safety_ms,
        min_margin_ms=binding.settings.min_margin_ms,
        deep_min_urgency=binding.settings.deep_min_urgency,
        escalate_after_timeouts=binding.settings.escalate_after_timeouts,
        weights=binding.settings.urgency.weights(),
    )


def deadline_ticks(timeout_ms: int) -> int:
    """티어 타임아웃(ms) → 틱 예산. 하네스의 데드라인 판정은 틱으로 한다(§3.6)."""
    return max(1, -(-timeout_ms // TICK_MS))


def allowed_tier_specs(specs: Mapping[str, TierSpec]) -> dict[Tier, TierSpec]:
    """설정의 티어 이름을 검증해 정렬된 사전으로 돌려준다(모르는 이름은 설정 오류)."""
    resolved: dict[Tier, TierSpec] = {}
    for name, spec in specs.items():
        if name not in TIER_ORDER:
            raise ValueError(f"unknown tier {name!r} (use {', '.join(TIER_ORDER)})")
        resolved[name] = spec
    return resolved


def tier_sequence(*, sides: Sequence[Side]) -> tuple[tuple[Side, Tier], ...]:
    """(진영, 티어) 순회 순서 — 정렬된 고정 순서(결정론, N-8)."""
    return tuple((side, tier) for side in sorted(sides) for tier in TIER_ORDER)


__all__ = [
    "DEFAULT_MAX_OUTPUT_TOKENS",
    "RoutingSpec",
    "SeatTierState",
    "TierBinding",
    "TierSpec",
    "UrgencyWeightSpec",
    "allowed_tier_specs",
    "build_tier_binding",
    "deadline_ticks",
    "plan_for",
    "tier_deadline_ms",
    "tier_env_names",
    "tier_output_tokens",
    "tier_sequence",
    "urgency_signals",
]
