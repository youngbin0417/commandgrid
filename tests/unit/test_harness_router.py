"""단위: 명령 라우팅 — 판정 기록·인간 잠금·중복 사격·전달 지연 (SPEC §6.4, §6.5)."""

from __future__ import annotations

import pytest

from commandgrid.core.ids import sector
from commandgrid.core.orders import MoveOrder, SupportFireOrder
from commandgrid.core.units import HumanLock
from commandgrid.harness.router import DeliveryQueue, OrderRouter
from commandgrid.harness.scheduler import Decision


def _move(
    *,
    order_id: str = "ord-000000-001",
    unit_id: str = "BLU-INF-101",
    side: str = "BLUE",
    issuer: str = "BOT",
    priority: int = 1,
    issued_at: int = 0,
    expires_at: int = 60,
) -> MoveOrder:
    return MoveOrder(
        order_id=order_id,
        side=side,  # type: ignore[arg-type]
        issuer=issuer,  # type: ignore[arg-type]
        issued_at_tick=issued_at,
        expires_at_tick=expires_at,
        priority=priority,
        unit_id=unit_id,  # type: ignore[arg-type]
        to=sector(5, 8),
    )


def _decision(*orders: object, side: str = "BLUE", tick: int = 0) -> Decision:
    return Decision(
        agent_id="rulebot-blue-battalion",
        side=side,  # type: ignore[arg-type]
        role="BATTALION",
        formation_id=None,
        snapshot_tick=tick,
        orders=tuple(orders),  # type: ignore[arg-type]
        status="OK",
        latency_ms=1,
    )


def test_human_order_creates_lock_and_ai_is_blocked(world) -> None:
    router = OrderRouter(human_lock_ticks=300)
    human = _move(issuer="HUMAN", priority=0)
    result = router.route(world, decisions=(), human_orders=(human,))
    assert [routed.verdict.status for routed in result.routed] == ["ACCEPT"]
    assert [(lock.unit_id, lock.until_tick) for lock in result.locks] == [("BLU-INF-101", 300)]
    assert result.accepted == (human,)

    locked = world.model_copy(update={"human_locks": result.locks})
    blocked = router.route(
        locked,
        decisions=(_decision(_move(order_id="ord-000000-002", issuer="BOT")),),
        human_orders=(),
    )
    assert blocked.routed[0].verdict.reason == "HUMAN_LOCK"
    assert blocked.accepted == ()


def test_human_can_still_command_a_locked_unit(world) -> None:
    router = OrderRouter()
    locked = world.model_copy(
        update={
            "human_locks": (
                HumanLock(unit_id="BLU-INF-101", side="BLUE", since_tick=0, until_tick=300),
            )
        }
    )
    result = router.route(locked, decisions=(), human_orders=(_move(issuer="HUMAN", priority=0),))
    assert result.accepted
    assert result.locks[0].until_tick == 300


def test_duplicate_support_fire_on_same_sector_is_rejected(world) -> None:
    router = OrderRouter()

    def fire(order_id: str) -> SupportFireOrder:
        return SupportFireOrder(
            order_id=order_id,
            side="BLUE",
            issuer="BOT",
            issued_at_tick=0,
            expires_at_tick=60,
            priority=1,
            battery_id="BLU-ART-101",
            target=sector(10, 9),
            rounds=2,
        )

    result = router.route(
        world,
        decisions=(_decision(fire("ord-000000-010"), fire("ord-000000-011")),),
        human_orders=(),
    )
    statuses = [routed.verdict.status for routed in result.routed]
    assert statuses == ["ACCEPT", "REJECT"]
    assert result.routed[1].verdict.reason == "DUPLICATE"
    assert len(result.accepted) == 1


def test_expired_order_is_rejected_with_reason(world) -> None:
    router = OrderRouter()
    stale = _move(order_id="ord-000000-020", issued_at=0, expires_at=60)
    later = world.model_copy(update={"tick": 100})
    result = router.route(later, decisions=(_decision(stale, tick=0),), human_orders=())
    assert result.routed[0].verdict.reason == "EXPIRED"
    assert result.accepted == ()


def test_colliding_order_ids_are_reidentified_deterministically(world) -> None:
    router = OrderRouter()
    first = _move(order_id="ord-000000-001", unit_id="BLU-INF-101")
    second = _move(order_id="ord-000000-001", unit_id="BLU-INF-102")
    result = router.route(world, decisions=(_decision(first, second),), human_orders=())
    ids = [routed.order.order_id for routed in result.routed]
    assert len(set(ids)) == 2
    assert ids[0] == "ord-000000-001"
    assert ids[1] == "ord-000000-700"
    assert result.routed[1].reidentified is True


def test_expired_locks_are_purged(world) -> None:
    router = OrderRouter()
    later = world.model_copy(update={"tick": 400})
    later = later.model_copy(
        update={
            "human_locks": (
                HumanLock(unit_id="BLU-INF-101", side="BLUE", since_tick=0, until_tick=300),
            )
        }
    )
    result = router.route(later, decisions=(), human_orders=())
    assert result.locks == ()


def test_claim_and_release_override(world) -> None:
    router = OrderRouter(human_lock_ticks=300)
    locks = router.claim(world, side="BLUE", unit_id="BLU-ARM-101")
    assert [(lock.unit_id, lock.until_tick) for lock in locks] == [("BLU-ARM-101", 300)]
    claimed = world.model_copy(update={"human_locks": locks})
    # 명령마다 잠금이 갱신된다(H-2).
    again = world.model_copy(update={"human_locks": locks, "tick": 200})
    refreshed = router.claim(again, side="BLUE", unit_id="BLU-ARM-101")
    assert refreshed[0].until_tick == 500
    assert router.release(claimed, unit_id="BLU-ARM-101") == ()
    with pytest.raises(ValueError):
        router.claim(world, side="RED", unit_id="BLU-ARM-101")


def test_delivery_queue_respects_due_tick_and_order() -> None:
    queue = DeliveryQueue()
    first = _move(order_id="ord-000000-030")
    second = _move(order_id="ord-000000-031")
    third = _move(order_id="ord-000000-032")
    queue.push(first, due_tick=5)
    queue.push(second, due_tick=3)
    queue.push(third, due_tick=5)
    assert queue.due_ticks() == (3, 5, 5)
    assert queue.drain(3) == (second,)
    assert len(queue) == 2
    assert queue.drain(4) == ()
    assert queue.drain(5) == (first, third)
    assert len(queue) == 0
