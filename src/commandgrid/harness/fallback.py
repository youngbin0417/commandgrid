"""단일 C2 좌석의 안전망 — 결정론 폴백 (설계 §4.11, R-23).

좌석이 하나라는 것은 **실패 지점도 하나**라는 뜻이다. TOC 관점에서 그것은 결함이 아니라 전제이므로,
대신 "지휘가 멈추지 않는 경로"를 계약으로 둔다. 이 모듈이 그 경로다.

| 상황 | 폴백 |
|---|---|
| 타임아웃·어댑터 오류 **3연속** | 목표에 인접한 유닛은 `defend`, MSR이 `SEVERED`면
공병·보급 유닛이 `resupply`, 나머지는 `hold` |
| 예산 소진 | 같은 폴백(무료·결정론) |
| `no_tier_fits`·`prompt_over_cap` | 같은 폴백 |

세 가지를 지킨다.

1. **순수하다** — 스냅샷만 읽는다. 시계·난수·네트워크·LLM이 없다. 같은 스냅샷이면 같은 바이트가
   나온다.
2. **모델의 결정으로 세지 않는다** — 하네스가 `Decision.fallback=true`로 표시하고 성과·신용·비용
   계산의 분모에서 뺀다(§4.11, 모의 성공 금지).
3. **명령 판정은 그대로다** — 폴백 주문도 `parse_order` → `validate_order`를 지나는 같은 `Order`다.
   판정을 우회하지 않으므로 거부되면 거부로 남는다.
"""

from __future__ import annotations

from typing import Any, Literal

from ..core.ids import Sector
from ..core.orders import DefendOrder, HoldOrder, Order, ResupplyOrder
from ..core.snapshot import FogOfWarSnapshot, UnitView

#: 연속 실패 임계(§4.11). 이 수에 닿은 관측부터 폴백이 지휘를 이어받는다.
FALLBACK_STREAK_THRESHOLD: int = 3
#: 폴백 주문의 `order_id` 번호대. 모델·룰봇(0~)과 인간(900~) 사이를 비워 둔다.
FALLBACK_ORDER_OFFSET: int = 800
#: 폴백 주문의 유효 기간(틱). 기본 cadence(50)보다 길어 다음 주기까지 살아 있다.
FALLBACK_LIFETIME_TICKS: int = 60
#: 목표에 "인접"한 유닛의 반경(섹터).
FALLBACK_DEFEND_RADIUS: int = 1

FallbackReason = Literal[
    "timeout_streak",
    "adapter_error_streak",
    "budget_exhausted",
    "no_tier_fits",
    "prompt_over_cap",
]

#: 보급을 맡을 수 있는 병종(MSR 복구·수송). 병종 이름이 아니라 카탈로그의 병종 값이다.
SUPPLY_KINDS: frozenset[str] = frozenset({"SUPPLY", "ENGINEER"})


def _nearest_sector(sector: Sector, candidates: tuple[Sector, ...]) -> Sector | None:
    """결정적 최근접 — 거리, 그 다음 (x, y). 목표 순서가 흔들려도 결과가 흔들리지 않게."""
    best: Sector | None = None
    best_key: tuple[int, int, int] | None = None
    for candidate in candidates:
        key = (sector.chebyshev(candidate), candidate.x, candidate.y)
        if best_key is None or key < best_key:
            best, best_key = candidate, key
    return best


def _needy_unit(units: tuple[UnitView, ...], *, exclude: UnitView) -> UnitView | None:
    """탄약이 가장 적은 유닛(동률은 unit_id 순). 보급 대상이 없으면 None."""
    candidates = [u for u in units if u.unit_id != exclude.unit_id]
    if not candidates:
        return None
    return min(candidates, key=lambda u: (u.ammo, u.unit_id))


def _envelope(snapshot: FogOfWarSnapshot, index: int, reason: FallbackReason) -> dict[str, Any]:
    return {
        "order_id": f"ord-{snapshot.tick:06d}-{FALLBACK_ORDER_OFFSET + index:03d}",
        "side": snapshot.side,
        "issuer": "SYSTEM",  # 모델도 봇도 아니다 — 폴백임이 봉투에 남는다
        "issued_at_tick": snapshot.tick,
        "expires_at_tick": snapshot.tick + FALLBACK_LIFETIME_TICKS,
        "priority": 2,  # 모델 결정(1)보다 후순위 — 같은 틱이면 모델이 이긴다
        "intent_ref": None if snapshot.intent is None else snapshot.intent.intent_id,
        "rationale": f"deterministic fallback: {reason}"[:280],
    }


def fallback_orders(
    snapshot: FogOfWarSnapshot,
    *,
    reason: FallbackReason = "timeout_streak",
    max_orders: int | None = None,
) -> tuple[Order, ...]:
    """이 스냅샷에 대한 결정론 기본 태스크. 좌석 상한(기본 `snapshot.max_orders`)까지만 낸다."""
    budget = snapshot.max_orders if max_orders is None else max_orders
    if budget < 1 or not snapshot.own_units:
        return ()
    locked = frozenset(snapshot.human_controlled)
    objective_sectors = tuple(o.sector for o in snapshot.objectives)
    route_severed = any(view.status == "SEVERED" for view in snapshot.supply)

    orders: list[Order] = []
    for unit in snapshot.own_units:
        if len(orders) >= budget:
            break
        if unit.unit_id in locked:
            continue
        envelope = _envelope(snapshot, len(orders), reason)
        target = _nearest_sector(unit.sector, objective_sectors)
        if route_severed and unit.kind in SUPPLY_KINDS:
            receiver = _needy_unit(snapshot.own_units, exclude=unit)
            if receiver is not None:
                orders.append(
                    ResupplyOrder(
                        **envelope,
                        supplier_id=unit.unit_id,
                        receiver_id=receiver.unit_id,
                        urgency="EMERGENCY",
                    )
                )
                continue
        if target is not None and unit.sector.chebyshev(target) <= FALLBACK_DEFEND_RADIUS:
            orders.append(
                DefendOrder(
                    **envelope,
                    unit_id=unit.unit_id,
                    sector=unit.sector,
                    posture="HASTY",
                )
            )
            continue
        orders.append(HoldOrder(**envelope, unit_id=unit.unit_id))
    return tuple(orders)
