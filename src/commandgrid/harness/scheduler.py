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
from dataclasses import dataclass
from typing import Literal, cast

from ..core.agents import AgentAdapter, AsyncAgentAdapter
from ..core.ids import TICK_MS, Side
from ..core.orders import Order
from ..core.snapshot import FogOfWarSnapshot, Role, build_snapshot
from ..core.world import WorldState
from .budget import BudgetTracker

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
    기본값을 쓰므로 기존 매치 동작은 바뀌지 않는다.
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
    ) -> AgentSlot:
        descriptor = agent.describe()
        deadline_ticks = max(1, -(-descriptor.max_latency_ms // TICK_MS))
        return cls(
            agent=agent,
            side=side,
            role=role,
            cadence_ticks=max(1, cadence_ticks),
            formation_id=formation_id,
            deadline_ticks=deadline_ticks,
            allowed_orders=allowed_orders,
            max_orders=max_orders,
            valid_ticks=valid_ticks,
        )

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
    """관측 1회의 결과. 폐기·오류도 데이터로 남긴다(모의 성공 금지, §6.3)."""

    agent_id: str
    side: Side
    role: Role
    formation_id: str | None
    snapshot_tick: int
    orders: tuple[Order, ...]
    status: DecisionStatus
    latency_ms: int
    error: str | None = None


@dataclass
class _Pending:
    slot: AgentSlot
    snapshot: FogOfWarSnapshot
    future: Future[list[Order]]
    submitted_at: float


class AgentScheduler:
    """cadence에 맞춰 어댑터를 돌리고, 끝난 결정만 회수한다."""

    def __init__(
        self,
        slots: Sequence[AgentSlot],
        *,
        mode: SchedulerMode = "inline",
        tracker: BudgetTracker | None = None,
        max_workers: int | None = None,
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

    @property
    def mode(self) -> SchedulerMode:
        return self._mode

    @property
    def slots(self) -> tuple[AgentSlot, ...]:
        return self._slots

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    def trigger(self, world: WorldState) -> tuple[Decision, ...]:
        """이 틱에 due인 슬롯의 관측을 낸다. threaded 모드는 제출만 하고 돌아온다."""
        immediate: list[Decision] = [*self._skipped]
        self._skipped.clear()
        for slot in self._slots:
            if not slot.due(world.tick):
                continue
            blocked = self._tracker.blocked_reason(slot.side) if self._tracker else None
            if blocked is not None:
                immediate.append(
                    Decision(
                        agent_id=slot.agent_id,
                        side=slot.side,
                        role=slot.role,
                        formation_id=slot.formation_id,
                        snapshot_tick=world.tick,
                        orders=(),
                        status="SKIPPED",
                        latency_ms=0,
                        error=blocked,
                    )
                )
                continue
            snapshot = slot.snapshot(world)
            if self._executor is None:
                immediate.append(self._run_inline(slot, snapshot))
                continue
            future = self._executor.submit(_call_adapter, slot.agent, snapshot)
            self._pending.append(
                _Pending(
                    slot=slot,
                    snapshot=snapshot,
                    future=future,
                    submitted_at=time.perf_counter(),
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
            deadline_tick = min(
                pending.snapshot.valid_until_tick,
                pending.snapshot.tick + pending.slot.deadline_ticks,
            )
            if not pending.future.done():
                if tick > deadline_tick:
                    decisions.append(
                        self._decision(
                            pending,
                            status="TIMEOUT",
                            orders=(),
                            error="deadline exceeded",
                        )
                    )
                    self._charge(pending.slot, _elapsed_ms(pending.submitted_at))
                else:
                    remaining.append(pending)
                continue
            try:
                orders = pending.future.result()
            except TimeoutError:
                # 어댑터가 자기 데드라인에서 먼저 포기한 경우(LLM). 대기 시간이 아니라
                # 결정 시간 초과로 계상한다(§6.3: 타임아웃을 정상으로 계산하지 않는다).
                decisions.append(
                    self._decision(
                        pending,
                        status="TIMEOUT",
                        orders=(),
                        error="adapter timed out",
                    )
                )
                self._charge(pending.slot, _elapsed_ms(pending.submitted_at))
                continue
            except Exception as exc:  # 어댑터 경계: 사유를 데이터로 남긴다
                decisions.append(
                    self._decision(
                        pending,
                        status="ERROR",
                        orders=(),
                        error=_error_text(exc),
                    )
                )
                self._charge(pending.slot, _elapsed_ms(pending.submitted_at))
                continue
            if tick > deadline_tick:
                decisions.append(
                    self._decision(
                        pending,
                        status="TIMEOUT",
                        orders=(),
                        error=f"late result discarded (deadline {deadline_tick})",
                    )
                )
                self._charge(pending.slot, _elapsed_ms(pending.submitted_at))
                continue
            latency_ms = _elapsed_ms(pending.submitted_at)
            self._charge(pending.slot, latency_ms)
            decisions.append(
                self._decision(
                    pending, status="OK", orders=tuple(orders), error=None, latency_ms=latency_ms
                )
            )
        self._pending = remaining
        return tuple(decisions)

    def close(self) -> None:
        if self._executor is not None:
            self._executor.shutdown(wait=False, cancel_futures=True)
            self._executor = None

    def _run_inline(self, slot: AgentSlot, snapshot: FogOfWarSnapshot) -> Decision:
        started = time.perf_counter()
        try:
            orders = _call_adapter(slot.agent, snapshot)
        except TimeoutError:
            latency_ms = _elapsed_ms(started)
            self._charge(slot, latency_ms)
            return Decision(
                agent_id=slot.agent_id,
                side=slot.side,
                role=slot.role,
                formation_id=slot.formation_id,
                snapshot_tick=snapshot.tick,
                orders=(),
                status="TIMEOUT",
                latency_ms=latency_ms,
                error="adapter timed out",
            )
        except Exception as exc:  # 어댑터 경계: 사유를 데이터로 남긴다
            latency_ms = _elapsed_ms(started)
            self._charge(slot, latency_ms)
            return Decision(
                agent_id=slot.agent_id,
                side=slot.side,
                role=slot.role,
                formation_id=slot.formation_id,
                snapshot_tick=snapshot.tick,
                orders=(),
                status="ERROR",
                latency_ms=latency_ms,
                error=_error_text(exc),
            )
        latency_ms = _elapsed_ms(started)
        self._charge(slot, latency_ms)
        return Decision(
            agent_id=slot.agent_id,
            side=slot.side,
            role=slot.role,
            formation_id=slot.formation_id,
            snapshot_tick=snapshot.tick,
            orders=tuple(orders),
            status="OK",
            latency_ms=latency_ms,
            error=None,
        )

    def _decision(
        self,
        pending: _Pending,
        *,
        status: DecisionStatus,
        orders: tuple[Order, ...],
        error: str | None,
        latency_ms: int | None = None,
    ) -> Decision:
        return Decision(
            agent_id=pending.slot.agent_id,
            side=pending.slot.side,
            role=pending.slot.role,
            formation_id=pending.slot.formation_id,
            snapshot_tick=pending.snapshot.tick,
            orders=orders,
            status=status,
            latency_ms=_elapsed_ms(pending.submitted_at) if latency_ms is None else latency_ms,
            error=error,
        )

    def _charge(self, slot: AgentSlot, latency_ms: int) -> None:
        """모델 호출 1회를 진영 예산에 계상한다. 실패한 호출도 소비는 기록한다(D-7)."""
        if self._tracker is None:
            return
        usage = _take_usage(slot.agent)
        self._tracker.charge(
            slot.side,
            tokens_in=usage.tokens_in,
            tokens_out=usage.tokens_out,
            cached_tokens_in=usage.cached_tokens_in,
            latency_ms=usage.latency_ms or latency_ms,
            orders_dropped=usage.orders_dropped,
            retries=usage.retries,
        )


def _call_adapter(agent: Agent, snapshot: FogOfWarSnapshot) -> list[Order]:
    """동기·비동기 어댑터 모두 지금 스레드 안에서 끝까지 돌린다."""
    result = cast("list[Order] | Awaitable[list[Order]]", agent.observe(snapshot))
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


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:200]
