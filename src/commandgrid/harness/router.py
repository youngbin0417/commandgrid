"""명령 라우팅 — 검증·거부 사유·전달 지연·인간 잠금 (SPEC §3.3 P0, §6.4, §6.5).

규칙(플랫폼·사거리·통신·잠금)은 `core.orders.validate_order`가 소유한다. 하네스는 그 판정을
**기록**하고, 명령을 결정적으로 정렬하며, 인간 개입의 잠금과 전달 지연을 관리한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from ..core.ids import Side, UnitId
from ..core.orders import (
    Order,
    OrderContext,
    OrderVerdict,
    SupportFireOrder,
    target_unit_id,
    validate_order,
)
from ..core.units import HumanLock
from ..core.world import WorldState
from .scheduler import Decision

OrderSource = Literal["agent", "human", "approval"]

#: 같은 틱에 두 역할(사령관·부대장)이 같은 order_id를 낼 수 있다. 룰봇은 `ord-{tick}-{n}`을
#: 쓰므로 충돌이 실제로 생긴다. 로그에서 명령 하나를 하나로 셀 수 있게 하네스가 빈 번호를
#: 결정적으로 배정한다(규칙 값은 건드리지 않는다).
REASSIGNED_SEQ_START: int = 700


@dataclass(frozen=True)
class RoutedOrder:
    order: Order
    verdict: OrderVerdict
    source: OrderSource
    reidentified: bool = False
    #: 어느 결정의 주문인가 — 신용 행과 명령을 `(side, decision_seq)`로 이어 붙이는 키다.
    #: 사람 명령은 결정이 없으므로 `None`이다(설계 §9.2).
    decision_side: Side | None = None
    decision_seq: int | None = None


@dataclass(frozen=True)
class RouteResult:
    accepted: tuple[Order, ...]
    routed: tuple[RoutedOrder, ...]
    locks: tuple[HumanLock, ...]


def order_context(world: WorldState, side: Side) -> OrderContext:
    """검증에 필요한 세계의 최소 투영. 엔진과 같은 함수를 쓴다."""
    return OrderContext(
        side=side,
        phase=world.phase,
        tick=world.tick,
        units=world.units,
        formations=world.formations,
        human_locks=world.human_locks,
        naval_rounds=world.naval_rounds,
        air_pool=world.air_pool(side),
        terrain=world.terrain,
        ontology=world.ontology,
        baked=world.baked,
    )


class OrderRouter:
    """틱 하나의 명령을 결정적으로 정렬·검증하고 판정 사유를 남긴다."""

    def __init__(self, *, human_lock_ticks: int = 300) -> None:
        self.human_lock_ticks = human_lock_ticks

    def route(
        self,
        world: WorldState,
        *,
        decisions: tuple[Decision, ...],
        human_orders: tuple[Order, ...],
        approval_orders: tuple[Order, ...] = (),
    ) -> RouteResult:
        """이 틱의 명령을 한 번에 판정한다.

        `approval_orders`는 오퍼레이터가 **승인한** COA 항이다(P4-6). `issuer=HUMAN`·`priority=0`
        이지만 오퍼레이터가 조종을 인수한 것이 아니므로 부대 잠금(H-2)을 걸지 않는다 — AI 계획의
        허가와 직권 지휘는 다른 개입이다(§4.5).
        """
        candidates: list[tuple[OrderSource, Order, Decision | None]] = [
            ("agent", order, decision) for decision in decisions for order in decision.orders
        ]
        candidates.extend(("human", order, None) for order in human_orders)
        candidates.extend(("approval", order, None) for order in approval_orders)
        if not candidates:
            return RouteResult(
                accepted=(),
                routed=(),
                locks=self._active_locks(world),
            )

        reidentified: set[str] = set()
        ordered = self._unique_orders(candidates, reidentified)
        contexts: dict[Side, OrderContext] = {}
        routed: list[RoutedOrder] = []
        accepted: list[Order] = []
        locks = self._active_locks(world)
        fire_targets: set[tuple[Side, int, int]] = set()

        for source, order, decision in ordered:
            context = contexts.get(order.side)
            if context is None:
                context = order_context(world, order.side)
                contexts[order.side] = context
            verdict = validate_order(context, order)
            if verdict.accepted and isinstance(order, SupportFireOrder):
                key = (order.side, order.target.x, order.target.y)
                if key in fire_targets:
                    verdict = OrderVerdict(
                        status="REJECT",
                        reason="DUPLICATE",
                        detail="target sector already under fire",
                    )
                else:
                    fire_targets.add(key)
            routed.append(
                RoutedOrder(
                    order=order,
                    verdict=verdict,
                    source=source,
                    reidentified=order.order_id in reidentified,
                    decision_side=None if decision is None else decision.side,
                    decision_seq=None if decision is None else decision.decision_seq,
                )
            )
            if not verdict.accepted:
                continue
            accepted.append(order)
            if source == "human":
                locks = self._lock_for(world, locks, order)
        return RouteResult(accepted=tuple(accepted), routed=tuple(routed), locks=locks)

    def validate_one(self, world: WorldState, order: Order) -> OrderVerdict:
        """접수 시점의 예비 판정(인간 명령 즉답용). 집행 시 엔진이 다시 판정한다."""
        return validate_order(order_context(world, order.side), order)

    def claim(
        self,
        world: WorldState,
        *,
        side: Side,
        unit_id: UnitId,
        lock_ticks: int | None = None,
    ) -> tuple[HumanLock, ...]:
        """부대를 클릭해 직접 잡는다(H-2). 명령 없이도 잠금이 생긴다."""
        unit = world.unit(unit_id)
        if unit.side != side:
            raise ValueError(f"unit {unit_id} does not belong to {side}")
        return self._lock_unit(
            world, self._active_locks(world), side=side, unit_id=unit_id, lock_ticks=lock_ticks
        )

    def release(self, world: WorldState, *, unit_id: UnitId) -> tuple[HumanLock, ...]:
        """잠금 해제(Esc → AI 복귀, H-4). 잠금이 없으면 그대로 둔다."""
        return tuple(lock for lock in self._active_locks(world) if lock.unit_id != unit_id)

    def _active_locks(self, world: WorldState) -> tuple[HumanLock, ...]:
        return tuple(
            sorted(
                (lock for lock in world.human_locks if lock.until_tick > world.tick),
                key=lambda lock: (lock.unit_id, lock.side),
            )
        )

    def _lock_for(
        self, world: WorldState, locks: tuple[HumanLock, ...], order: Order
    ) -> tuple[HumanLock, ...]:
        unit_id = target_unit_id(order)
        if unit_id is None:
            return locks
        return self._lock_unit(world, locks, side=order.side, unit_id=unit_id, lock_ticks=None)

    def _lock_unit(
        self,
        world: WorldState,
        locks: tuple[HumanLock, ...],
        *,
        side: Side,
        unit_id: UnitId,
        lock_ticks: int | None,
    ) -> tuple[HumanLock, ...]:
        until = world.tick + (lock_ticks or self.human_lock_ticks)
        refreshed: list[HumanLock] = []
        found = False
        for lock in locks:
            if lock.unit_id != unit_id:
                refreshed.append(lock)
                continue
            found = True
            refreshed.append(lock.model_copy(update={"until_tick": max(lock.until_tick, until)}))
        if not found:
            refreshed.append(
                HumanLock(unit_id=unit_id, side=side, since_tick=world.tick, until_tick=until)
            )
        return tuple(sorted(refreshed, key=lambda lock: (lock.unit_id, lock.side)))

    def _unique_orders(
        self,
        candidates: list[tuple[OrderSource, Order, Decision | None]],
        reidentified: set[str],
    ) -> tuple[tuple[OrderSource, Order, Decision | None], ...]:
        used: set[str] = set()
        next_seq = REASSIGNED_SEQ_START
        ordered: list[tuple[OrderSource, Order, Decision | None]] = []
        for source, order, decision in sorted(
            candidates,
            key=lambda item: (
                item[0] == "agent",  # 인간 명령·승인 항이 먼저 잡히도록(우선순위 0과 함께)
                item[1].priority,
                item[1].order_id,
                item[1].side,
            ),
        ):
            if order.order_id in used:
                while True:
                    candidate = f"ord-{order.issued_at_tick:06d}-{next_seq:03d}"
                    next_seq += 1
                    if candidate not in used:
                        break
                order = order.model_copy(update={"order_id": candidate})
                reidentified.add(candidate)
            used.add(order.order_id)
            ordered.append((source, order, decision))
        return tuple(ordered)


class DeliveryQueue:
    """전달 지연을 틱 예산으로 강제한다(하네스가 소유). 삽입 순서가 곧 결정적 순서다."""

    def __init__(self) -> None:
        self._items: list[tuple[int, int, Order]] = []
        self._seq = 0

    def __len__(self) -> int:
        return len(self._items)

    def push(self, order: Order, *, due_tick: int) -> None:
        self._items.append((due_tick, self._seq, order))
        self._seq += 1

    def drain(self, tick: int) -> tuple[Order, ...]:
        due: list[tuple[int, int, Order]] = []
        waiting: list[tuple[int, int, Order]] = []
        for item in self._items:
            (due if item[0] <= tick else waiting).append(item)
        self._items = waiting
        due.sort(key=lambda item: (item[0], item[1]))
        return tuple(order for _, _, order in due)

    def pending_count(self, side: Side) -> int:
        """전달 대기 중인 명령 수(진영별) — `order_validity` 분모의 진영별 계상(#28)."""
        return sum(1 for _, _, order in self._items if order.side == side)

    def due_ticks(self) -> tuple[int, ...]:
        return tuple(sorted(item[0] for item in self._items))
