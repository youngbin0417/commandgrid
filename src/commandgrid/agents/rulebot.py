"""0토큰 결정론 룰봇 — LLM 없이 매치가 완주된다는 계약의 기준 구현."""

from __future__ import annotations

from collections.abc import Callable

from ..core.agents import AgentDescriptor
from ..core.bake import BakedOntology
from ..core.ids import Sector, Side
from ..core.orders import (
    AttackOrder,
    HoldOrder,
    JamOrder,
    MoveOrder,
    NavalGunfireOrder,
    Order,
    ResupplyOrder,
    SortieOrder,
    SupportFireOrder,
)
from ..core.snapshot import FogOfWarSnapshot
from ..core.units import naval_in_range

Envelope = Callable[[int], dict[str, object]]


class RuleBotAdapter:
    """0토큰 결정론 봇. LLM 없이도 매치가 완주된다는 계약의 기준 구현.

    좌석이 하나인 v0.3(`TOC-C2`)에서는 **한 관측으로 기동·화력·소티·전자전을 함께** 낸다
    (`_integrated`). 역할별 분기(`COMMANDER` 사격·소티만, `BATTALION` 부대 단위)는 레거시 3좌석
    대조군의 경로로 남긴다 — 대조군이 달라지면 비교가 아니다(§4.7).
    """

    def __init__(self, side: Side, *, agent_id: str | None = None) -> None:
        self.side: Side = side
        self._agent_id = agent_id or f"rulebot-{side.lower()}"

    def describe(self) -> AgentDescriptor:
        return AgentDescriptor(agent_id=self._agent_id, kind="RULE_BOT", max_latency_ms=200)

    def observe(self, snapshot: FogOfWarSnapshot) -> list[Order]:
        if snapshot.side != self.side:
            raise ValueError("snapshot side does not match bot side")
        budget = snapshot.max_orders
        offset = 0 if self.side == "BLUE" else 500
        tick = snapshot.tick
        # 봇도 온톨로지를 읽는다 — 사거리를 코드에 적지 않는다. 읽는 것은 카탈로그 원문이 아니라
        # 교전 시작에 컴파일된 bake 테이블이다(조회 O(1), I-11).
        # 테이블이 없는 관측이면 사격 명령을 내지 않는다(추측 사거리 금지).
        baked = snapshot.baked

        def oid(n: int) -> str:
            return f"ord-{tick:06d}-{offset + n:03d}"

        def base(n: int) -> dict[str, object]:
            return {
                "order_id": oid(n),
                "side": self.side,
                "issuer": "BOT",
                "issued_at_tick": tick,
                "expires_at_tick": tick + 60,
                "priority": 1,
                "intent_ref": snapshot.intent.intent_id if snapshot.intent else None,
                "rationale": "rulebot heuristic",
            }

        if _integrated(snapshot):
            return self._integrated(snapshot, base, baked)
        if snapshot.role == "COMMANDER":
            return self._theater_orders(snapshot, base, baked)[:budget]
        if snapshot.role == "SORTIE":
            return []
        return self._unit_orders(snapshot, base, baked)[:budget]

    # ---------- 좌석 모드 ----------

    def _integrated(
        self, snapshot: FogOfWarSnapshot, base: Envelope, baked: BakedOntology | None
    ) -> list[Order]:
        """단일 C2 좌석 — 전구 지휘를 한 응답으로.

        지휘소가 하나이므로 같은 유닛에 명령이 겹쳐 서로 덮어쓰는 일이 없다(§4.1).
        """
        budget = snapshot.max_orders
        orders = self._theater_orders(snapshot, base, baked)
        orders.extend(self._unit_orders(snapshot, base, baked, start=len(orders)))
        return orders[:budget]

    def _theater_orders(
        self, snapshot: FogOfWarSnapshot, base: Envelope, baked: BakedOntology | None
    ) -> list[Order]:
        """전구 자산(함포·항공)만 쓰는 명령. 레거시 사령관 좌석과 C2 좌석이 같은 판단을 쓴다."""
        orders: list[Order] = []
        if snapshot.contacts and baked is not None:
            target = snapshot.contacts[0]
            if snapshot.phase == "H_HOUR" and naval_in_range(target.sector_estimate, baked):
                orders.append(NavalGunfireOrder(**base(0), target=target.sector_estimate, rounds=1))
        ready = {r.role: r.ready for r in snapshot.air.ready}
        if ready.get("ISR", 0) > 0 and not snapshot.contacts:
            orders.append(
                SortieOrder(
                    **base(len(orders)),
                    role="ISR",
                    sector=_objective_sector(snapshot),
                    mission="RECON",
                )
            )
        elif ready.get("CAS", 0) > 0 and len(snapshot.contacts) >= 2:
            orders.append(
                SortieOrder(
                    **base(len(orders)),
                    role="CAS",
                    sector=snapshot.contacts[0].sector_estimate,
                    mission="CAS",
                )
            )
        return orders

    def _unit_orders(
        self,
        snapshot: FogOfWarSnapshot,
        base: Envelope,
        baked: BakedOntology | None,
        *,
        start: int = 0,
    ) -> list[Order]:
        """유닛별 통합 지휘 — 화력·기동·보급·전자전을 한 사람이 정한다(중복 지휘 없음)."""
        orders: list[Order] = []
        budget = snapshot.max_orders - start
        if budget <= 0:
            return orders
        human = set(snapshot.human_controlled)
        contacts = list(snapshot.contacts)
        objectives = sorted(snapshot.objectives, key=lambda o: (o.status == "OWN", o.weight * -1))
        goal: Sector = (
            snapshot.intent.main_effort
            if snapshot.intent is not None
            else (objectives[0].sector if objectives else Sector(x=16, y=10))
        )
        low_ammo = [u for u in snapshot.own_units if u.ammo < 250 and u.kind != "SUPPLY"]

        for unit in snapshot.own_units:
            if len(orders) >= budget:
                break
            if unit.unit_id in human:
                continue
            nearest = min(
                contacts,
                key=lambda c: unit.sector.chebyshev(c.sector_estimate),
                default=None,
            )
            n = start + len(orders)
            if unit.kind == "ARTILLERY" and nearest is not None:
                indirect = 0 if baked is None else baked.reach(unit.kind, "INDIRECT_FIRE")
                if indirect and unit.sector.chebyshev(nearest.sector_estimate) <= indirect:
                    orders.append(
                        SupportFireOrder(
                            **base(n),
                            battery_id=unit.unit_id,
                            target=nearest.sector_estimate,
                            rounds=4,
                            duration_ticks=60,
                        )
                    )
            elif unit.kind == "EW" and nearest is not None:
                jam_reach = 0 if baked is None else baked.reach(unit.kind, "JAMMING")
                if jam_reach and unit.sector.chebyshev(nearest.sector_estimate) <= jam_reach:
                    orders.append(
                        JamOrder(
                            **base(n),
                            unit_id=unit.unit_id,
                            target=nearest.sector_estimate,
                            duration_ticks=200,
                        )
                    )
                elif unit.sector.chebyshev(goal) > 1:
                    orders.append(MoveOrder(**base(n), unit_id=unit.unit_id, to=goal, mode="TRACK"))
            elif unit.kind == "SUPPLY" and low_ammo:
                orders.append(
                    ResupplyOrder(
                        **base(n),
                        supplier_id=unit.unit_id,
                        receiver_id=low_ammo[0].unit_id,
                        urgency="PRIORITY",
                    )
                )
            elif nearest is not None and unit.sector.chebyshev(nearest.sector_estimate) <= 4:
                orders.append(
                    AttackOrder(
                        **base(n),
                        unit_id=unit.unit_id,
                        target=nearest.sector_estimate,
                        fire="DIRECT",
                    )
                )
            elif unit.sector.chebyshev(goal) > 1:
                orders.append(MoveOrder(**base(n), unit_id=unit.unit_id, to=goal, mode="TRACK"))
            elif unit.sector.chebyshev(goal) <= 1:
                orders.append(HoldOrder(**base(n), unit_id=unit.unit_id))
        if not orders and snapshot.own_units:
            first = snapshot.own_units[0]
            orders.append(HoldOrder(**base(start), unit_id=first.unit_id))
        return orders


def _integrated(snapshot: FogOfWarSnapshot) -> bool:
    """단일 C2 좌석인가 — 프로토콜 역할이 아니라 **좌석 스펙**이 정한다.

    역할을 늘리면 `protocol_version`까지 올라가므로(§4.1) 역할은 `COMMANDER`로 두고, 좌석이
    기동(`move`)까지 허용하면 통합 지휘로 판단한다. 레거시 사령관 좌석은 5종만 받으므로 이
    분기에 들어오지 않는다 — 두 경로가 섞이지 않는다.
    """
    return snapshot.role == "COMMANDER" and "move" in snapshot.allowed_orders


def _objective_sector(snapshot: FogOfWarSnapshot) -> Sector:
    if snapshot.objectives:
        return snapshot.objectives[0].sector
    return Sector(x=16, y=10)
