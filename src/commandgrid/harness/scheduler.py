"""어댑터 스케줄 실행 — cadence·데드라인·비블로킹 (SPEC §3.6, D-5, N-19).

엔진은 어댑터를 기다리지 않는다. 두 가지 모드가 있다.

- `inline`: 관측을 그 틱에 그대로 실행한다. 룰봇처럼 데드라인(200 ms)이 틱(100 ms)보다
  짧고 결정적인 어댑터에 쓴다. 헤드리스 실행·결정론 테스트의 기본.
- `threaded`: 관측을 작업 스레드에 던지고 **기다리지 않는다**. 결과는 다음 틱에 회수하며,
  스냅샷 유효기간(`valid_until_tick`)이나 데드라인을 넘긴 결과는 **폐기**하고
  `TIMEOUT`으로 계상한다(부대는 마지막 태스크를 계속한다).

데드라인은 밀리초를 틱 예산으로 환산해 강제한다. 그래야 8배속·가속 모드에서도 판정이
같은 규칙을 따른다.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Awaitable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from typing import Any, Literal, cast

from ..agents.league.router import TierPlan
from ..core.agents import AgentAdapter, AsyncAgentAdapter, PreparedPrompt, PromptAwareAdapter
from ..core.ids import TICK_MS, Side
from ..core.orders import Order
from ..core.snapshot import FogOfWarSnapshot, Role, build_snapshot
from ..core.world import WorldState
from .approval import ApprovalQueue
from .budget import SIDES, BudgetTracker
from .fallback import FALLBACK_STREAK_THRESHOLD, FallbackReason, fallback_orders
from .prompt_budget import (
    PROMPT_CAP_TOKENS,
    PromptPlan,
    PromptTelemetry,
    assemble,
)
from .tier import SeatTierState, TierBinding, deadline_ticks, plan_for

Agent = AgentAdapter | AsyncAgentAdapter
SchedulerMode = Literal["inline", "threaded"]
DecisionStatus = Literal["OK", "TIMEOUT", "ERROR", "SKIPPED"]


@dataclass(frozen=True)
class UsageDelta:
    """어댑터가 보고한 한 관측의 소비. 룰봇은 전부 0이다."""

    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    latency_ms: int = 0
    orders_dropped: int = 0
    retries: int = 0


@dataclass(frozen=True)
class AgentSlot:
    """한 어댑터의 한 역할. 같은 어댑터가 사령관·부대장 두 슬롯을 가질 수 있다.

    `allowed_orders`·`max_orders`·`valid_ticks`는 **좌석 스펙 오버라이드**다(K-4). None이면 역할
    기본값을 쓰므로 기존 매치 동작은 바뀌지 않는다. `seat_id`는 좌석 식별자(N-27)이고,
    `fallback`이 켜진 좌석(단일 C2)만 실패 시 결정론 폴백을 낸다(§4.11).
    """

    agent: Agent
    side: Side
    role: Role
    cadence_ticks: int
    formation_id: str | None = None
    deadline_ticks: int = 15
    allowed_orders: tuple[str, ...] | None = None
    max_orders: int | None = None
    valid_ticks: int | None = None
    seat_id: str | None = None
    fallback: bool = False
    #: 2티어 라우팅(P4-4). `None`이면 좌석은 한 어댑터로 돈다(`tier="fixed"`).
    tiers: TierBinding | None = None

    @classmethod
    def for_agent(
        cls,
        agent: Agent,
        side: Side,
        role: Role,
        *,
        cadence_ticks: int,
        formation_id: str | None = None,
        allowed_orders: tuple[str, ...] | None = None,
        max_orders: int | None = None,
        valid_ticks: int | None = None,
        deadline_ticks: int | None = None,
        seat_id: str | None = None,
        fallback: bool = False,
        tiers: TierBinding | None = None,
    ) -> AgentSlot:
        descriptor = agent.describe()
        ticks = (
            max(1, -(-descriptor.max_latency_ms // TICK_MS))
            if deadline_ticks is None
            else max(1, deadline_ticks)
        )
        return cls(
            agent=agent,
            side=side,
            role=role,
            cadence_ticks=max(1, cadence_ticks),
            formation_id=formation_id,
            deadline_ticks=ticks,
            allowed_orders=allowed_orders,
            max_orders=max_orders,
            valid_ticks=valid_ticks,
            seat_id=seat_id,
            fallback=fallback,
            tiers=tiers,
        )

    @property
    def seat_key(self) -> str:
        """계수 키. 좌석 식별자가 없으면(구 호출자) 진영·역할로 만든다."""
        return self.seat_id or f"{self.side}:{self.role}"

    def snapshot(self, world: WorldState) -> FogOfWarSnapshot:
        """이 좌석이 이번에 볼 관측. 좌석 스펙 오버라이드를 그대로 건다."""
        return build_snapshot(
            world,
            self.side,
            self.role,
            formation_id=self.formation_id,
            allowed_orders=self.allowed_orders,
            max_orders=self.max_orders,
            valid_ticks=self.valid_ticks,
        )

    @property
    def agent_id(self) -> str:
        return self.agent.describe().agent_id

    def due(self, tick: int) -> bool:
        return tick % self.cadence_ticks == 0


@dataclass(frozen=True)
class Decision:
    """관측 1회의 결과. 폐기·오류도 데이터로 남긴다(모의 성공 금지, §6.3).

    `prompt_tokens`·`tokens_*`·`cost_usd_micro`는 **그 관측 하나의** 계상이다. 결정 단위 신용
    (`harness/credit.py`)이 행에 그대로 싣고, 벽시계 `latency_ms`는 행에 넣지 않는다(재현).
    """

    agent_id: str
    side: Side
    role: Role
    formation_id: str | None
    snapshot_tick: int
    orders: tuple[Order, ...]
    status: DecisionStatus
    latency_ms: int
    error: str | None = None
    seat_id: str | None = None
    #: 이 주문들이 모델이 아니라 **결정론 폴백**에서 나왔는가(성과·비용 분모 제외, §4.11).
    fallback: bool = False
    #: 그 관측의 프롬프트 추정 토큰·절삭 목록·상한 초과 여부(§7.4). 룰봇은 0/빈 값이다.
    prompt_tokens: int = 0
    prompt_trims: tuple[str, ...] = ()
    prompt_over_cap: bool = False
    #: 어댑터가 보고한 소비 — 결정 단위 비용의 근거다(µUSD 정수, SD-7).
    tokens_in: int = 0
    tokens_out: int = 0
    cached_tokens_in: int = 0
    cost_usd_micro: int = 0
    #: 스키마 위반으로 폐기된 명령·재요청 수 — `routing.jsonl` 한 행이 그 관측의 값을 싣는다(§8.6).
    orders_dropped: int = 0
    retries: int = 0
    #: 진영별 결정 번호(0부터, 회수 순서). 신용 행의 조인 키다(설계 §9.2).
    decision_seq: int | None = None
    #: 이 결정이 부른 티어(§8.6). 라우팅이 없으면 `fixed`, 부르지 않았으면 `none`.
    tier: str = "fixed"
    #: 라우터 계획 원문(사유·여유·긴급도). `routing.jsonl` 행의 근거다(P4-4).
    plan: TierPlan | None = None
    #: COA 봉투(P4-6). `orders`는 **승인 게이트를 지난 실행 항만** 담는다.
    coa_id: str = ""
    coa_actions: int = 0
    coa_rationale: int = 0
    coa_risk: str = ""
    #: 고영향 항을 붙잡았는가(§4.4) — `orders`에서 빠진 항의 수가 `approval_held`다.
    approval_required: bool = False
    approval_held: int = 0
    approval_triggers: tuple[str, ...] = ()


@dataclass
class _Pending:
    slot: AgentSlot
    agent: Agent
    snapshot: FogOfWarSnapshot
    future: Future[list[Order]]
    submitted_at: float
    plan: PromptPlan | None = None
    tier_plan: TierPlan | None = None


class AgentScheduler:
    """cadence에 맞춰 어댑터를 돌리고, 끝난 결정만 회수한다."""

    def __init__(
        self,
        slots: Sequence[AgentSlot],
        *,
        mode: SchedulerMode = "inline",
        tracker: BudgetTracker | None = None,
        max_workers: int | None = None,
        prompt_cap_tokens: int = PROMPT_CAP_TOKENS,
        approval: ApprovalQueue | None = None,
    ) -> None:
        self._slots: tuple[AgentSlot, ...] = tuple(
            sorted(
                slots,
                key=lambda s: (s.side, s.role, s.formation_id or "", s.cadence_ticks),
            )
        )
        self._mode = mode
        self._tracker = tracker
        self._executor: ThreadPoolExecutor | None = (
            ThreadPoolExecutor(
                max_workers=max_workers or 4,
                thread_name_prefix="cg-agent",
            )
            if mode == "threaded"
            else None
        )
        self._pending: list[_Pending] = []
        self._skipped: list[Decision] = []
        #: 좌석별 모델 호출 수 — cadence x 길이 계약(540/진영)의 실측 근거다.
        self._calls_by_seat: dict[str, int] = {}
        #: 좌석별 연속 실패(TIMEOUT·ERROR) 수. 임계를 넘으면 폴백으로 지휘를 잇는다.
        self._failure_streak: dict[str, int] = {}
        self._fallback_by_seat: dict[str, int] = {}
        self._fallback_reasons: dict[str, int] = {}
        #: 프롬프트 상한(§7.1). 설정으로 낮출 수만 있다 — 2,200을 넘길 수는 없다(G-1).
        self._prompt_cap = prompt_cap_tokens
        #: 프롬프트 예산 계상(§7.4). `metrics.prompt_budget`으로 나간다.
        self._prompt = PromptTelemetry()
        #: 진영별 결정 번호 — 회수(생성) 순서 그대로. 신용 행이 이 번호로 결정을 가리킨다.
        self._seq: dict[Side, int] = {side: 0 for side in SIDES}
        #: 좌석별 라우팅 이력(연속 타임아웃·최근 명령 수·티어 선택). 라우터 입력의 세션 몫이다.
        self._tier_state: dict[str, SeatTierState] = {}
        #: 2티어 좌석만 따로 — 결정의 `seat_id`로 바인딩을 되찾아 이력을 남긴다.
        self._tier_seats: dict[str, TierBinding] = {
            slot.seat_key: slot.tiers for slot in self._slots if slot.tiers is not None
        }
        #: 승인 게이트(P4-6). 없으면 COA를 기록하지 않는다.
        self._approval = approval

    @property
    def mode(self) -> SchedulerMode:
        return self._mode

    @property
    def slots(self) -> tuple[AgentSlot, ...]:
        return self._slots

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    @property
    def calls_by_seat(self) -> dict[str, int]:
        return dict(sorted(self._calls_by_seat.items()))

    @property
    def tier_calls(self) -> dict[str, dict[str, int]]:
        """좌석별 티어 호출 수 — 라우팅이 실제로 움직였는지 보는 실측값이다(§8.7)."""
        return {
            key: dict(sorted(state.calls_by_tier.items()))
            for key, state in sorted(self._tier_state.items())
        }

    @property
    def prompt_telemetry(self) -> PromptTelemetry:
        """프롬프트 예산 계상기 — 러너가 `metrics.prompt_budget`으로 옮긴다."""
        return self._prompt

    @property
    def prompt_cap_tokens(self) -> int:
        return self._prompt_cap

    @property
    def fallback_summary(self) -> dict[str, object]:
        """폴백 결정 수 — 모델 결정과 **분리해** 센다(모의 성공 금지, §4.11)."""
        return {
            "decisions": sum(self._fallback_by_seat.values()),
            "by_seat": dict(sorted(self._fallback_by_seat.items())),
            "by_reason": dict(sorted(self._fallback_reasons.items())),
            "threshold": FALLBACK_STREAK_THRESHOLD,
        }

    def trigger(self, world: WorldState) -> tuple[Decision, ...]:
        """이 틱에 due인 슬롯의 관측을 낸다. threaded 모드는 제출만 하고 돌아온다.

        2티어 좌석(P4-4)은 **부르기 전에** 라우터로 티어를 정한다. 티어는 프롬프트 조립 이전에
        정해지므로 "잰 프롬프트"와 "보낸 프롬프트"가 갈라지지 않고, `none`이면 아예 부르지 않는다.
        """
        immediate: list[Decision] = [*self._skipped]
        self._skipped.clear()
        for slot in self._slots:
            if not slot.due(world.tick):
                continue
            snapshot = slot.snapshot(world)
            tier_plan = self._plan_tier(slot, snapshot)
            blocked = self._tracker.blocked_reason(slot.side) if self._tracker else None
            if blocked is not None:
                # 예산 소진 — 라우터는 부르지 않고, 그 사실을 `budget_guard` 행으로 남긴다(§8.5).
                immediate.append(
                    self._skip(
                        slot,
                        world,
                        blocked,
                        snapshot=snapshot,
                        tier_plan=_none_plan(tier_plan),
                    )
                )
                continue
            agent = slot.agent
            if tier_plan is not None:
                if tier_plan.tier == "none":
                    immediate.append(
                        self._skip(
                            slot,
                            world,
                            tier_plan.reason,
                            snapshot=snapshot,
                            tier_plan=tier_plan,
                        )
                    )
                    continue
                binding = slot.tiers
                if binding is None:  # 위에서 tiers가 있음을 확인했다(계약)
                    raise RuntimeError("tier plan without a tier binding")
                agent = binding.agents[tier_plan.tier]
            plan = self._plan_prompt(agent, snapshot)
            if plan is not None and plan.skipped:
                # L4 — 상한을 넘긴 채로는 부르지 않는다(N-26). 폴백 좌석은 결정론으로 지휘를 잇는다.
                self._prompt.note(plan, executed=False)
                immediate.append(
                    self._skip(
                        slot,
                        world,
                        plan.budget.reason or "",
                        snapshot=snapshot,
                        plan=plan,
                        tier_plan=_over_cap_plan(tier_plan),
                    )
                )
                continue
            if self._executor is None:
                immediate.append(self._run_inline(slot, agent, snapshot, plan, tier_plan))
                continue
            if plan is not None:
                # 스레드에 던지는 순간이 곧 "모델을 부른" 순간이다(결과 회수는 다음 틱).
                self._prompt.note(plan, executed=True)
            future = self._executor.submit(_call_adapter, agent, snapshot, plan)
            self._pending.append(
                _Pending(
                    slot=slot,
                    agent=agent,
                    snapshot=snapshot,
                    future=future,
                    submitted_at=time.perf_counter(),
                    plan=plan,
                    tier_plan=tier_plan,
                )
            )
        return tuple(immediate)

    def collect(self, tick: int) -> tuple[Decision, ...]:
        """끝난 결정을 회수한다. 데드라인을 넘긴 결과는 폐기한다."""
        if not self._pending:
            return ()
        decisions: list[Decision] = []
        remaining: list[_Pending] = []
        for pending in self._pending:
            # 티어 타임아웃이 있으면 그 값이 이 호출의 데드라인이다(§8.2).
            # 좌석 데드라인을 넘지 않는다.
            budget_ticks = (
                pending.slot.deadline_ticks
                if pending.tier_plan is None
                else deadline_ticks(pending.tier_plan.timeout_ms)
            )
            deadline_tick = min(
                pending.snapshot.valid_until_tick,
                pending.snapshot.tick + budget_ticks,
            )
            if not pending.future.done():
                if tick > deadline_tick:
                    self._note_call(pending.slot)
                    usage, cost = self._charge(
                        pending.slot, pending.agent, _elapsed_ms(pending.submitted_at)
                    )
                    decisions.append(
                        self._pending_failed(
                            pending, "TIMEOUT", "deadline exceeded", usage=usage, cost=cost
                        )
                    )
                else:
                    remaining.append(pending)
                continue
            try:
                orders = pending.future.result()
            except TimeoutError:
                # 어댑터가 자기 데드라인에서 먼저 포기한 경우(LLM). 대기 시간이 아니라
                # 결정 시간 초과로 계상한다(§6.3: 타임아웃을 정상으로 계산하지 않는다).
                self._note_call(pending.slot)
                usage, cost = self._charge(
                    pending.slot, pending.agent, _elapsed_ms(pending.submitted_at)
                )
                decisions.append(
                    self._pending_failed(
                        pending, "TIMEOUT", "adapter timed out", usage=usage, cost=cost
                    )
                )
                continue
            except Exception as exc:  # 어댑터 경계: 사유를 데이터로 남긴다
                self._note_call(pending.slot)
                usage, cost = self._charge(
                    pending.slot, pending.agent, _elapsed_ms(pending.submitted_at)
                )
                decisions.append(
                    self._pending_failed(pending, "ERROR", _error_text(exc), usage=usage, cost=cost)
                )
                continue
            self._note_call(pending.slot)
            if tick > deadline_tick:
                usage, cost = self._charge(
                    pending.slot, pending.agent, _elapsed_ms(pending.submitted_at)
                )
                decisions.append(
                    self._pending_failed(
                        pending,
                        "TIMEOUT",
                        f"late result discarded (deadline {deadline_tick})",
                        usage=usage,
                        cost=cost,
                    )
                )
                continue
            latency_ms = _elapsed_ms(pending.submitted_at)
            usage, cost = self._charge(pending.slot, pending.agent, latency_ms)
            self._failure_streak[pending.slot.seat_key] = 0
            decisions.append(
                self._decision(
                    pending,
                    status="OK",
                    orders=tuple(orders),
                    error=None,
                    latency_ms=latency_ms,
                    usage=usage,
                    cost=cost,
                )
            )
        self._pending = remaining
        for decision in decisions:
            self._note_decision_tier(decision)
        return tuple(decisions)

    def close(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None

    def _plan_prompt(self, agent: Agent, snapshot: FogOfWarSnapshot) -> PromptPlan | None:
        """이 관측의 프롬프트를 조립하고 상한을 강제한다(§7). 규칙 엔진(룰봇)은 대상이 아니다.

        어댑터가 섹션을 드러내면(`PromptAwareAdapter`) 조립·추정·절삭을 여기서 하고, 그 바이트를
        `PreparedPrompt`로 돌려준다 — 어댑터가 따로 조립하면 "잰 것"과 "보낸 것"이 갈라진다.
        티어가 달라도 프롬프트는 같다(모델만 바뀐다) — prefix 캐시가 티어 사이에서도 히트한다.
        """
        if not isinstance(agent, PromptAwareAdapter):
            return None
        sections = agent.prompt_sections(snapshot)
        return assemble(
            sections=sections,
            payload=snapshot.payload(),
            build_prefix=lambda drop: agent.static_prefix(snapshot, drop=drop),
            cap_tokens=self._prompt_cap,
        )

    def _plan_tier(self, slot: AgentSlot, snapshot: FogOfWarSnapshot) -> TierPlan | None:
        """이 관측의 티어 계획. 2티어 좌석이 아니면 없다(단일 티어 = `fixed`).

        `approval_pending`은 **실값**이다(P4-6): 보류 중인 COA 항이 있으면 라우터는 `deep`로 올리지
        않는다 — 승인 지연 중에 결론을 바꾸지 않기 위해서다(§8.1). 직전 기각은 긴급도 항
        `operator_override_last`로 올라간다.
        """
        binding = slot.tiers
        if binding is None:
            return None
        state = self._tier_state.setdefault(slot.seat_key, SeatTierState())
        return plan_for(
            slot=slot,
            binding=binding,
            snapshot=snapshot,
            state=state,
            budget_micro_left=self._budget_left(slot.side),
            approval_pending=0
            if self._approval is None
            else self._approval.pending_count(slot.side),
            operator_override_last=(
                False if self._approval is None else self._approval.last_rejected(slot.side)
            ),
        )

    def _budget_left(self, side: Side) -> int | None:
        """잔여 비용 예산(µUSD). 상한이 없으면 `None`(무제한)이고 가드는 통과한다."""
        if self._tracker is None:
            return None
        limit, _ = self._tracker.quota(side).cost_limit()
        if limit is None:
            return None
        return max(0, limit - self._tracker.usage(side).cost_usd_micro)

    def _note_decision_tier(self, decision: Decision) -> None:
        """결정 1건을 좌석의 라우팅 이력에 반영한다 — 다음 관측의 긴급도·에스컬레이션 입력이다."""
        key = decision.seat_id or f"{decision.side}:{decision.role}"
        if key not in self._tier_seats:
            return
        state = self._tier_state.setdefault(key, SeatTierState())
        plan = decision.plan
        tier = None if plan is None or plan.tier == "none" else plan.tier
        state.note(
            tier=tier,
            orders=len(decision.orders),
            timed_out=decision.status == "TIMEOUT",
        )

    def _skip(
        self,
        slot: AgentSlot,
        world: WorldState,
        reason: str,
        *,
        snapshot: FogOfWarSnapshot | None = None,
        plan: PromptPlan | None = None,
        tier_plan: TierPlan | None = None,
    ) -> Decision:
        """모델을 부르지 않는다(예산 소진·프롬프트 상한 초과·후보 티어 없음).

        폴백 좌석은 무료·결정론 주문으로 지휘를 잇는다 — 건너뛴 호출은 모델 결정으로 세지 않는다
        (§4.11·§7.4). 라우터가 부르지 않기로 한 결정도 **행을 남긴다**(`chosen_tier="none"`).
        """
        view = snapshot if snapshot is not None else slot.snapshot(world)
        orders: tuple[Order, ...] = ()
        fallback = False
        if slot.fallback:
            orders = self._fallback(slot, view, _fallback_reason(reason))
            fallback = bool(orders)
        seq = self._take_seq(slot.side)
        gated, coa_fields = self._gate(
            slot=slot,
            snapshot=view,
            orders=orders,
            payload=None,
            seq=seq,
            status="SKIPPED",
        )
        decision = Decision(
            agent_id=slot.agent_id,
            side=slot.side,
            role=slot.role,
            formation_id=slot.formation_id,
            snapshot_tick=view.tick,
            orders=gated,
            status="SKIPPED",
            latency_ms=0,
            error=reason,
            seat_id=slot.seat_id,
            fallback=fallback,
            decision_seq=seq,
            tier=_tier_name(tier_plan),
            plan=tier_plan,
            **self._prompt_fields(plan),
            **coa_fields,
        )
        self._note_decision_tier(decision)
        return decision

    def _run_inline(
        self,
        slot: AgentSlot,
        agent: Agent,
        snapshot: FogOfWarSnapshot,
        plan: PromptPlan | None = None,
        tier_plan: TierPlan | None = None,
    ) -> Decision:
        started = time.perf_counter()
        if plan is not None:
            self._prompt.note(plan, executed=True)
        try:
            orders = _call_adapter(agent, snapshot, plan)
        except TimeoutError:
            latency_ms = _elapsed_ms(started)
            self._note_call(slot)
            usage, cost = self._charge(slot, agent, latency_ms)
            return self._failed(
                slot,
                snapshot,
                latency_ms,
                "TIMEOUT",
                "adapter timed out",
                usage=usage,
                cost=cost,
                plan=plan,
                tier_plan=tier_plan,
            )
        except Exception as exc:  # 어댑터 경계: 사유를 데이터로 남긴다
            latency_ms = _elapsed_ms(started)
            self._note_call(slot)
            usage, cost = self._charge(slot, agent, latency_ms)
            return self._failed(
                slot,
                snapshot,
                latency_ms,
                "ERROR",
                _error_text(exc),
                usage=usage,
                cost=cost,
                plan=plan,
                tier_plan=tier_plan,
            )
        latency_ms = _elapsed_ms(started)
        self._note_call(slot)
        usage, cost = self._charge(slot, agent, latency_ms)
        self._failure_streak[slot.seat_key] = 0
        seq = self._take_seq(slot.side)
        gated, coa_fields = self._gate(
            slot=slot,
            snapshot=snapshot,
            orders=tuple(orders),
            payload=_take_coa(agent),
            seq=seq,
            status="OK",
        )
        decision = Decision(
            agent_id=slot.agent_id,
            side=slot.side,
            role=slot.role,
            formation_id=slot.formation_id,
            snapshot_tick=snapshot.tick,
            orders=gated,
            status="OK",
            latency_ms=latency_ms,
            error=None,
            seat_id=slot.seat_id,
            tokens_in=usage.tokens_in,
            tokens_out=usage.tokens_out,
            cached_tokens_in=usage.cached_tokens_in,
            cost_usd_micro=cost,
            orders_dropped=usage.orders_dropped,
            retries=usage.retries,
            decision_seq=seq,
            tier=_tier_name(tier_plan),
            plan=tier_plan,
            **self._prompt_fields(plan),
            **coa_fields,
        )
        self._note_decision_tier(decision)
        return decision

    def _failed(
        self,
        slot: AgentSlot,
        snapshot: FogOfWarSnapshot,
        latency_ms: int,
        status: DecisionStatus,
        error: str,
        *,
        usage: UsageDelta,
        cost: int,
        plan: PromptPlan | None = None,
        tier_plan: TierPlan | None = None,
    ) -> Decision:
        """실패한 관측 하나. 폴백 좌석은 **연속 임계**를 넘었을 때만 지휘를 이어받는다(§4.11)."""
        streak = self._failure_streak.get(slot.seat_key, 0) + 1
        self._failure_streak[slot.seat_key] = streak
        orders: tuple[Order, ...] = ()
        fallback = False
        if slot.fallback and streak >= FALLBACK_STREAK_THRESHOLD:
            reason: FallbackReason = (
                "adapter_error_streak" if status == "ERROR" else "timeout_streak"
            )
            orders = self._fallback(slot, snapshot, reason)
            fallback = bool(orders)
        seq = self._take_seq(slot.side)
        gated, coa_fields = self._gate(
            slot=slot,
            snapshot=snapshot,
            orders=orders,
            payload=None,
            seq=seq,
            status=status,
        )
        decision = Decision(
            agent_id=slot.agent_id,
            side=slot.side,
            role=slot.role,
            formation_id=slot.formation_id,
            snapshot_tick=snapshot.tick,
            orders=gated,
            status=status,
            latency_ms=latency_ms,
            error=error,
            seat_id=slot.seat_id,
            fallback=fallback,
            tokens_in=usage.tokens_in,
            tokens_out=usage.tokens_out,
            cached_tokens_in=usage.cached_tokens_in,
            cost_usd_micro=cost,
            orders_dropped=usage.orders_dropped,
            retries=usage.retries,
            decision_seq=seq,
            tier=_tier_name(tier_plan),
            plan=tier_plan,
            **self._prompt_fields(plan),
            **coa_fields,
        )
        self._note_decision_tier(decision)
        return decision

    def _fallback(
        self, slot: AgentSlot, snapshot: FogOfWarSnapshot, reason: FallbackReason
    ) -> tuple[Order, ...]:
        orders = fallback_orders(snapshot, reason=reason)
        if orders:
            key = slot.seat_key
            self._fallback_by_seat[key] = self._fallback_by_seat.get(key, 0) + 1
            self._fallback_reasons[reason] = self._fallback_reasons.get(reason, 0) + 1
        return orders

    def _note_call(self, slot: AgentSlot) -> None:
        key = slot.seat_key
        self._calls_by_seat[key] = self._calls_by_seat.get(key, 0) + 1

    def _take_seq(self, side: Side) -> int:
        """결정 하나에 진영별 번호를 매긴다. 생성 순서가 곧 번호다(결정론)."""
        value = self._seq[side]
        self._seq[side] = value + 1
        return value

    def _decision(
        self,
        pending: _Pending,
        *,
        status: DecisionStatus,
        orders: tuple[Order, ...],
        error: str | None,
        latency_ms: int | None = None,
        fallback: bool = False,
        usage: UsageDelta | None = None,
        cost: int = 0,
    ) -> Decision:
        meter = usage if usage is not None else UsageDelta()
        seq = self._take_seq(pending.slot.side)
        gated, coa_fields = self._gate(
            slot=pending.slot,
            snapshot=pending.snapshot,
            orders=orders,
            payload=_take_coa(pending.agent) if status == "OK" else None,
            seq=seq,
            status=status,
        )
        return Decision(
            agent_id=pending.slot.agent_id,
            side=pending.slot.side,
            role=pending.slot.role,
            formation_id=pending.slot.formation_id,
            snapshot_tick=pending.snapshot.tick,
            orders=gated,
            status=status,
            latency_ms=_elapsed_ms(pending.submitted_at) if latency_ms is None else latency_ms,
            error=error,
            seat_id=pending.slot.seat_id,
            fallback=fallback,
            tokens_in=meter.tokens_in,
            tokens_out=meter.tokens_out,
            cached_tokens_in=meter.cached_tokens_in,
            cost_usd_micro=cost,
            orders_dropped=meter.orders_dropped,
            retries=meter.retries,
            decision_seq=seq,
            tier=_tier_name(pending.tier_plan),
            plan=pending.tier_plan,
            **self._prompt_fields(pending.plan),
            **coa_fields,
        )

    def _pending_failed(
        self,
        pending: _Pending,
        status: DecisionStatus,
        error: str,
        *,
        usage: UsageDelta,
        cost: int,
    ) -> Decision:
        """스레드에서 돌아온 관측의 실패. 폴백 좌석은 연속 임계 뒤에 지휘를 이어받는다."""
        slot = pending.slot
        streak = self._failure_streak.get(slot.seat_key, 0) + 1
        self._failure_streak[slot.seat_key] = streak
        orders: tuple[Order, ...] = ()
        fallback = False
        if slot.fallback and streak >= FALLBACK_STREAK_THRESHOLD:
            reason: FallbackReason = (
                "adapter_error_streak" if status == "ERROR" else "timeout_streak"
            )
            orders = self._fallback(slot, pending.snapshot, reason)
            fallback = bool(orders)
        return self._decision(
            pending,
            status=status,
            orders=orders,
            error=error,
            fallback=fallback,
            usage=usage,
            cost=cost,
        )

    def _gate(
        self,
        *,
        slot: AgentSlot,
        snapshot: FogOfWarSnapshot,
        orders: tuple[Order, ...],
        payload: object | None,
        seq: int,
        status: DecisionStatus,
    ) -> tuple[tuple[Order, ...], dict[str, Any]]:
        """COA 검증·승인 게이트(P4-6). 실행할 항만 돌려주고 COA 계상을 함께 넘긴다.

        부르지 않은 결정(`SKIPPED`)·실패 결정에 모델의 고영향 항은 없다. 폴백 주문은 하네스가
        만든 결정로론 주문이므로 승인 대상이 아니다(성과 분모 제외와 같은 이유, §4.11).
        """
        if self._approval is None or status != "OK":
            return orders, {}
        if payload is None and not orders:
            return orders, {}
        result = self._approval.consider(
            payload=payload,
            orders=orders,
            snapshot=snapshot,
            side=slot.side,
            seat_id=slot.seat_key,
            decision_seq=seq,
            tick=snapshot.tick,
        )
        fields: dict[str, Any] = {
            "coa_id": result.coa.coa_id,
            "coa_actions": len(result.coa.actions),
            "coa_rationale": len(result.coa.rationale),
            "coa_risk": result.coa.risk.level,
            "approval_required": result.required,
            "approval_held": result.held_count,
            "approval_triggers": result.triggers,
        }
        return result.admitted, fields

    def _prompt_fields(self, plan: PromptPlan | None) -> dict[str, Any]:
        """결정 행에 싣는 프롬프트 계상(§7.4). 룰봇처럼 조립이 없으면 0/빈 값이다."""
        if plan is None:
            return {}
        return {
            "prompt_tokens": plan.budget.estimated_tokens,
            "prompt_trims": plan.budget.trims,
            "prompt_over_cap": plan.budget.over_cap,
        }

    def _charge(self, slot: AgentSlot, agent: Agent, latency_ms: int) -> tuple[UsageDelta, int]:
        """모델 호출 1회를 진영 예산에 계상한다. 실패한 호출도 소비는 기록한다(D-7).

        그 호출의 토큰·비용을 돌려준다 — 결정 단위 행이 그 관측 하나의 비용을 싣는다.
        """
        usage = _take_usage(agent)
        if self._tracker is None:
            return usage, 0
        self._tracker.charge(
            slot.side,
            tokens_in=usage.tokens_in,
            tokens_out=usage.tokens_out,
            cached_tokens_in=usage.cached_tokens_in,
            latency_ms=usage.latency_ms or latency_ms,
            orders_dropped=usage.orders_dropped,
            retries=usage.retries,
        )
        cost = self._tracker.price.cost_micro(
            tokens_in=usage.tokens_in,
            tokens_out=usage.tokens_out,
            cached_tokens_in=usage.cached_tokens_in,
        )
        return usage, cost


def _call_adapter(
    agent: Agent, snapshot: FogOfWarSnapshot, plan: PromptPlan | None = None
) -> list[Order]:
    """동기·비동기 어댑터 모두 지금 스레드 안에서 끝까지 돌린다.

    `plan`이 있으면 하네스가 예산을 맞춘 바이트를 `PreparedPrompt`로 넘긴다 —
    어댑터는 그대로 보낸다.
    """
    result: list[Order] | Awaitable[list[Order]]
    if plan is None:
        result = agent.observe(snapshot)
    else:
        prepared = cast("PromptAwareAdapter", agent)
        result = prepared.observe(
            snapshot, prompt=PreparedPrompt(prefix=plan.prefix, payload=plan.payload)
        )
    if inspect.isawaitable(result):
        return asyncio.run(_await_orders(result))
    return result


def _take_usage(agent: Agent) -> UsageDelta:
    """어댑터가 보고한 소비를 꺼낸다. 구형 `(tokens_in, tokens_out)` 튜플도 받아 준다."""
    reporter = getattr(agent, "take_usage", None)
    if not callable(reporter):
        return UsageDelta()
    reported: object = reporter()
    if reported is None:
        return UsageDelta()
    if isinstance(reported, tuple):
        pair = cast("tuple[int, int]", reported)
        return UsageDelta(tokens_in=int(pair[0]), tokens_out=int(pair[1]))
    return UsageDelta(
        tokens_in=int(getattr(reported, "tokens_in", 0) or 0),
        tokens_out=int(getattr(reported, "tokens_out", 0) or 0),
        cached_tokens_in=int(getattr(reported, "cached_tokens_in", 0) or 0),
        latency_ms=int(getattr(reported, "latency_ms", 0) or 0),
        orders_dropped=int(getattr(reported, "orders_dropped", 0) or 0),
        retries=int(getattr(reported, "retries", 0) or 0),
    )


async def _await_orders(awaitable: Awaitable[list[Order]]) -> list[Order]:
    return await awaitable


def _take_coa(agent: Agent) -> object | None:
    """어댑터가 붙잡아 둔 COA 봉투를 꺼낸다(P4-6). 없으면 `None` — 명령 배열로 접는다.

    `take_usage`와 같은 규약이다: 어댑터가 경계에서 원문을 보관하고 한 번 보고하면 비운다.
    """
    taker = getattr(agent, "take_coa", None)
    if not callable(taker):
        return None
    payload: object | None = taker()
    return payload


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _tier_name(plan: TierPlan | None) -> str:
    """결정 행의 티어 이름. 라우터를 지나지 않은 결정은 `fixed`다(설계 §8.6 이전 동작)."""
    return "fixed" if plan is None else plan.tier


def _none_plan(plan: TierPlan | None) -> TierPlan | None:
    """예산 소진으로 부르지 않을 때의 행 — `chosen_tier="none"`, 사유 `budget_guard`(§8.5)."""
    if plan is None:
        return None
    return replace(
        plan,
        tier="none",
        timeout_ms=0,
        max_output_tokens=0,
        reason="budget_guard",
        fallback_tier=None,
    )


def _over_cap_plan(plan: TierPlan | None) -> TierPlan | None:
    """L4로 부르지 않을 때의 행 — 티어를 골랐어도 `none`/`prompt_over_cap`으로 남긴다(§8.5)."""
    if plan is None:
        return None
    return replace(
        plan,
        tier="none",
        timeout_ms=0,
        max_output_tokens=0,
        reason="prompt_over_cap",
        fallback_tier=None,
    )


def _fallback_reason(reason: str) -> FallbackReason:
    """건너뛰기 사유 → 폴백 사유(§4.11). 라우터의 두 사유는 그대로 남긴다 — 폴백이 왜 필요했는지가
    성과 분모에서 보여야 한다(모의 성공 금지, §6.3)."""
    if reason in ("prompt_over_cap", "no_tier_fits"):
        return "prompt_over_cap" if reason == "prompt_over_cap" else "no_tier_fits"
    return "budget_exhausted"


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:200]
