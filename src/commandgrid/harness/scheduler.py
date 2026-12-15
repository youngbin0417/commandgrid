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
class AgentSlot:
    """한 어댑터의 한 역할. 같은 어댑터가 사령관·부대장 두 슬롯을 가질 수 있다."""

    agent: Agent
    side: Side
    role: Role
    cadence_ticks: int
    formation_id: str | None = None
    deadline_ticks: int = 15

    @classmethod
    def for_agent(
        cls,
        agent: Agent,
        side: Side,
        role: Role,
        *,
        cadence_ticks: int,
        formation_id: str | None = None,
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
            snapshot = build_snapshot(world, slot.side, slot.role, formation_id=slot.formation_id)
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
                else:
                    remaining.append(pending)
                continue
            try:
                orders = pending.future.result()
            except Exception as exc:  # 어댑터 경계: 사유를 데이터로 남긴다
                decisions.append(
                    self._decision(
                        pending,
                        status="ERROR",
                        orders=(),
                        error=_error_text(exc),
                    )
                )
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
                continue
            self._charge(pending.slot)
            decisions.append(self._decision(pending, status="OK", orders=tuple(orders), error=None))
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
        except Exception as exc:  # 어댑터 경계: 사유를 데이터로 남긴다
            return Decision(
                agent_id=slot.agent_id,
                side=slot.side,
                role=slot.role,
                formation_id=slot.formation_id,
                snapshot_tick=snapshot.tick,
                orders=(),
                status="ERROR",
                latency_ms=_elapsed_ms(started),
                error=_error_text(exc),
            )
        self._charge(slot)
        return Decision(
            agent_id=slot.agent_id,
            side=slot.side,
            role=slot.role,
            formation_id=slot.formation_id,
            snapshot_tick=snapshot.tick,
            orders=tuple(orders),
            status="OK",
            latency_ms=_elapsed_ms(started),
            error=None,
        )

    def _decision(
        self,
        pending: _Pending,
        *,
        status: DecisionStatus,
        orders: tuple[Order, ...],
        error: str | None,
    ) -> Decision:
        return Decision(
            agent_id=pending.slot.agent_id,
            side=pending.slot.side,
            role=pending.slot.role,
            formation_id=pending.slot.formation_id,
            snapshot_tick=pending.snapshot.tick,
            orders=orders,
            status=status,
            latency_ms=_elapsed_ms(pending.submitted_at),
            error=error,
        )

    def _charge(self, slot: AgentSlot) -> None:
        if self._tracker is None:
            return
        tokens_in, tokens_out = 0, 0
        reporter = getattr(slot.agent, "take_usage", None)
        if callable(reporter):
            reported = cast("tuple[int, int]", reporter())
            tokens_in, tokens_out = reported
        self._tracker.charge(slot.side, tokens_in=tokens_in, tokens_out=tokens_out)


def _call_adapter(agent: Agent, snapshot: FogOfWarSnapshot) -> list[Order]:
    """동기·비동기 어댑터 모두 지금 스레드 안에서 끝까지 돌린다."""
    result = cast("list[Order] | Awaitable[list[Order]]", agent.observe(snapshot))
    if inspect.isawaitable(result):
        return asyncio.run(_await_orders(result))
    return result


async def _await_orders(awaitable: Awaitable[list[Order]]) -> list[Order]:
    return await awaitable


def _elapsed_ms(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _error_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:200]
