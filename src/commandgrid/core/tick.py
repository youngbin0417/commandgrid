from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

from .agents import AgentAdapter
from .air import (
    CAP_HIT_MILLE,
    CAP_INTERCEPT_RANGE,
    CAP_KILL_MILLE,
    CAP_TARGET_ROLES,
    SAM_ENGAGE_RANGE,
    Sortie,
    aew_up,
    burn_fuel,
    sam_chances,
    sam_suppressed,
    sortie_downed,
    sortie_hit,
)
from .bake import BakedOntology
from .balance import scale
from .comms import Jammer, resolve_comms, worst_comms
from .ids import Sector, Side
from .ontology import Capability
from .orders import (
    AttackOrder,
    DefendOrder,
    JamOrder,
    MoveOrder,
    NavalGunfireOrder,
    Order,
    OrderContext,
    ReconOrder,
    ResupplyOrder,
    SortieOrder,
    SupportFireOrder,
    WithdrawOrder,
    validate_order,
)
from .snapshot import build_snapshot, merge_contacts, update_contacts
from .supply import SupplyRoute, accrue_uptime, decay_interdiction
from .terrain import TerrainMap, ridge_shadow
from .units import Unit, march_speed, unit_power
from .world import Event, WorldState

MOVE_TASKS = ("MOVE", "ATTACK", "WITHDRAW", "RECON", "RESUPPLY")


def fire_reach(
    baked: BakedOntology, terrain: TerrainMap, unit: Unit, capability: Capability
) -> int:
    """부대가 그 능력으로 닿는 거리 — bake 테이블 + 지형 보정(§4.4). 능력이 없으면 0.

    판정(`orders.validate_order`)과 집행(여기)이 같은 테이블을 본다. 카탈로그 조회는 없다(I-11).
    """
    band = terrain.cell(unit.sector).band
    return baked.reach(unit.kind, capability, band)


def repair_bonus(
    baked: BakedOntology, terrain: TerrainMap, units: dict[str, Unit], route: SupplyRoute
) -> int:
    """MSR_REPAIR — 보급로 근처의 살아 있는 공병이 차단 피해 회복을 앞당긴다(§2.4).

    능력·반경·세기·지형 효율은 모두 bake 테이블에 있다. 공병이 없으면 0이라 기존 동작과 같다.
    """
    for unit_id in sorted(units):
        unit = units[unit_id]
        if unit.side != route.side or unit.kind != "ENGINEER":
            continue
        if not unit.alive or unit.comms == "SEVERED":
            continue
        if not route.near(unit.sector, baked.msr_radius()):
            continue
        band = terrain.cell(unit.sector).band
        effectiveness = baked.effectiveness("ENGINEER", "MSR_REPAIR", band)
        return baked.msr_bonus_per_tick() * effectiveness // 1000
    return 0


def counter_uniform(seed: int, tick: int, purpose: str, a: str, b: str = "") -> int:
    """카운터 기반 난수. 전역 RNG 상태가 없어 호출 순서와 무관하게 결정적이다."""
    payload = f"{seed}|{tick}|{purpose}|{a}|{b}".encode()
    return int.from_bytes(hashlib.blake2b(payload, digest_size=8).digest(), "big")


def _roll(seed: int, tick: int, purpose: str, a: str, b: str = "") -> int:
    """0..999 균등."""
    return counter_uniform(seed, tick, purpose, a, b) % 1000


def _event(
    world: WorldState,
    out: list[Event],
    kind: str,
    *,
    side: Side | None,
    summary: str,
    sector: object | None = None,
    magnitude: int = 0,
) -> None:
    out.append(
        Event(
            event_id=f"evt-{world.tick:06d}-{len(out):04d}",
            tick=world.tick,
            kind=kind,
            side=side,
            sector=sector,
            summary=summary[:120],
            magnitude=magnitude,
        )
    )


def _apply_order(
    order: Order,
    units: dict[str, Unit],
    sorties: list[Sortie],
    world: WorldState,
    baked: BakedOntology,
) -> tuple[dict[str, Unit], list[Sortie], list[Event]]:
    """수락된 명령을 부대 태스크로 반영. 즉시 효과(포격·재밍·소티)도 여기서 만든다."""
    events: list[Event] = []
    if isinstance(order, SupportFireOrder):
        battery = units.get(order.battery_id)
        if (
            battery is None
            or battery.ammo < 50
            or battery.sector.chebyshev(order.target)
            > fire_reach(baked, world.terrain, battery, "INDIRECT_FIRE")
        ):
            return units, sorties, events
        damage_per_round = baked.damage(battery.kind, "INDIRECT_FIRE")
        ammo_per_round = baked.ammo_cost(battery.kind, "INDIRECT_FIRE")
        for enemy in world.units:
            if enemy.side == order.side or not enemy.alive:
                continue
            if enemy.sector.chebyshev(order.target) <= 1:
                dmg = scale(
                    order.rounds
                    * damage_per_round
                    * world.terrain.effect(enemy.sector).artillery_vuln
                    // 1000,
                    world.balance.artillery_scale,
                )
                hit = units[enemy.unit_id]
                units[enemy.unit_id] = hit.model_copy(
                    update={
                        "strength": max(0, hit.strength - dmg),
                        "suppression": min(1000, hit.suppression + 120),
                        "morale": max(
                            0,
                            hit.morale - scale(40, world.balance.morale_shock_scale),
                        ),
                    }
                )
        units[battery.unit_id] = battery.model_copy(
            update={
                "ammo": max(0, battery.ammo - order.rounds * ammo_per_round),
                "rounds_fired": battery.rounds_fired + order.rounds,
            }
        )
        events.append(
            Event(
                event_id=f"evt-{world.tick:06d}-{len(events):04d}",
                tick=world.tick,
                kind="ENGAGEMENT",
                side=order.side,
                sector=order.target,
                summary=f"artillery {order.rounds} rounds",
                magnitude=order.rounds,
            )
        )
        return units, sorties, events
    if isinstance(order, SortieOrder):
        pool = world.air_pool(order.side)
        if pool is not None and pool.available(order.role) > 0:
            count = sum(1 for s in sorties if s.side == order.side)
            sortie = Sortie(
                sortie_id=f"{order.side[:3]}-AIR-{count + 1:03d}",
                side=order.side,
                role=order.role,
                sector=order.sector,
                mission=order.mission,
            )
            # 생성한 소티는 반드시 상태에 들어가야 한다 — 들어가지 않으면 AEW 중계·정찰 시야·연료
            # 소모·RTB가 모두 죽은 코드가 된다(§2.5).
            sorties.append(sortie)
            events.append(
                Event(
                    event_id=f"evt-{world.tick:06d}-{len(events):04d}",
                    tick=world.tick,
                    kind="AIR_CONTACT",
                    side=order.side,
                    sector=order.sector,
                    summary=f"{order.role} sortie {sortie.sortie_id}",
                )
            )
        return units, sorties, events
    if isinstance(order, JamOrder):
        unit = units.get(order.unit_id)
        if unit is not None:
            events.append(
                Event(
                    event_id=f"evt-{world.tick:06d}-{len(events):04d}",
                    tick=world.tick,
                    kind="COMMS_SEVERED",
                    side=order.side,
                    sector=order.target,
                    summary="jamming mission",
                )
            )
        return units, sorties, events
    if isinstance(order, NavalGunfireOrder):
        for enemy in world.units:
            if enemy.side == order.side or not enemy.alive:
                continue
            if enemy.sector.chebyshev(order.target) <= 1:
                hit = units[enemy.unit_id]
                units[enemy.unit_id] = hit.model_copy(
                    update={
                        "strength": max(
                            0,
                            hit.strength
                            - scale(
                                order.rounds * baked.naval_damage(),
                                world.balance.naval_scale,
                            ),
                        ),
                        "suppression": min(1000, hit.suppression + 150),
                    }
                )
        return units, sorties, events

    unit_id = getattr(order, "unit_id", None)
    if unit_id is None:
        return units, sorties, events
    unit = units.get(str(unit_id))
    if unit is None:
        return units, sorties, events
    if isinstance(order, MoveOrder):
        updated = unit.model_copy(
            update={"task": "MOVE", "waypoint": order.to, "posture": "MOVING"}
        )
    elif isinstance(order, AttackOrder):
        updated = unit.model_copy(
            update={"task": "ATTACK", "waypoint": order.target, "posture": "MOVING"}
        )
    elif isinstance(order, DefendOrder):
        updated = unit.model_copy(
            update={"task": "DEFEND", "waypoint": order.sector, "posture": "DEFENDING"}
        )
    elif isinstance(order, WithdrawOrder):
        updated = unit.model_copy(
            update={"task": "WITHDRAW", "waypoint": order.to, "posture": "WITHDRAWING"}
        )
    elif isinstance(order, ReconOrder):
        updated = unit.model_copy(
            update={"task": "RECON", "waypoint": order.area, "posture": "MOVING"}
        )
    elif isinstance(order, ResupplyOrder):
        target = units.get(order.receiver_id)
        updated = unit.model_copy(
            update={
                "task": "RESUPPLY",
                "waypoint": target.sector if target else unit.sector,
                "posture": "MOVING",
            }
        )
    else:
        updated = unit.model_copy(update={"task": "HOLD", "waypoint": None, "posture": "IDLE"})
    units[unit.unit_id] = updated.model_copy(update={"last_order_id": order.order_id})
    return units, sorties, events


def _damage(
    attacker: Unit, defender: Unit, world: WorldState, baked: BakedOntology, purpose: str
) -> int:
    """직접사격 피해(정수). 엄폐·공격 배율·피해 제수는 `BalanceProfile`이 정한다."""
    profile = world.balance
    power = unit_power(attacker, baked)
    cover = scale(world.terrain.effect(defender.sector).cover, profile.cover_scale)
    roll = 700 + _roll(world.seed, world.tick, purpose, attacker.unit_id, defender.unit_id) % 600
    bonus = profile.fire_multiplier(attacker.side)
    raw = power * roll // 1000
    mitigated = raw * (1000 - cover) // 1000
    return max(1, scale(mitigated, bonus) // profile.damage_divisor)


def _centroid(points: tuple[Sector, ...]) -> Sector:
    """대대 지휘소는 생존 부대의 무게중심을 따라 이동한다(정수 평균)."""
    if not points:
        return Sector(x=1, y=1)
    return Sector(
        x=sum(p.x for p in points) // len(points),
        y=sum(p.y for p in points) // len(points),
    )


def _air_engagement(
    world: WorldState,
    units: dict[str, Unit],
    sorties: list[Sortie],
    events: list[Event],
    baked: BakedOntology,
) -> list[Sortie]:
    """P4b — 지상 SAM 대공 사격과 CAP 요격 (결정적 확률, §2.5·§4.6).

    소티에는 HP가 없다. 한 번의 판정이 세 갈래로 나뉜다: 격추(`LOST`) · 피격(연료 손실 + RTB) ·
    무효과. 순회는 `unit_id`·`sortie_id` 정렬로 고정해 호출 순서에 의존하지 않는다(N-8).
    """
    tick = world.tick
    by_id = {s.sortie_id: s for s in sorties}

    # 1) 지상 SAM → 사거리 내 적 소티. 매 교전마다 탄 1발을 쓴다.
    for unit_id in sorted(units):
        sam = units[unit_id]
        if sam.kind != "SAM" or not sam.alive or sam.ammo <= 0:
            continue
        suppressed = sam_suppressed(
            tuple(by_id[key] for key in sorted(by_id)), sam_side=sam.side, sector=sam.sector
        )
        kill, hit = sam_chances(suppressed)
        engaged = False
        for sortie_id in sorted(by_id):
            sortie = by_id[sortie_id]
            if sortie.side == sam.side or not sortie.effective:
                continue
            if sam.sector.chebyshev(sortie.sector) > SAM_ENGAGE_RANGE:
                continue
            engaged = True
            roll = _roll(world.seed, tick, "sam_engage", sam.unit_id, sortie_id)
            if roll < kill:
                by_id[sortie_id] = sortie_downed(sortie)
                _event(
                    world,
                    events,
                    "SORTIE_LOST",
                    side=sortie.side,
                    sector=sortie.sector,
                    summary=f"{sortie.role} {sortie_id} downed by SAM",
                    magnitude=1,
                )
            elif roll < hit:
                by_id[sortie_id] = sortie_hit(sortie)
                _event(
                    world,
                    events,
                    "AIR_CONTACT",
                    side=sortie.side,
                    sector=sortie.sector,
                    summary=f"{sortie.role} {sortie_id} hit, RTB",
                )
        if engaged:
            # 교전 1틱 = 발사 1회. 여러 표적을 동시에 조준해도 탄은 한 발씩만 쓴다.
            firing = units[sam.unit_id]
            cost = baked.ammo_cost(sam.kind, "AIR_DEFENSE") or 1
            units[sam.unit_id] = firing.model_copy(
                update={
                    "ammo": max(0, firing.ammo - cost),
                    "rounds_fired": firing.rounds_fired + 1,
                }
            )

    # 2) CAP → 사거리 내 적 ISR·AEW·CAS. 격추하면 CAP의 kills가 오른다.
    for cap_id in sorted(by_id):
        cap = by_id[cap_id]
        if cap.role != "CAP" or not cap.effective:
            continue
        for sortie_id in sorted(by_id):
            target = by_id[sortie_id]
            if target.side == cap.side or not target.effective:
                continue
            if target.role not in CAP_TARGET_ROLES:
                continue
            if cap.sector.chebyshev(target.sector) > CAP_INTERCEPT_RANGE:
                continue
            roll = _roll(world.seed, tick, "cap_intercept", cap_id, sortie_id)
            if roll < CAP_KILL_MILLE:
                by_id[sortie_id] = sortie_downed(target)
                by_id[cap_id] = by_id[cap_id].model_copy(update={"kills": by_id[cap_id].kills + 1})
                _event(
                    world,
                    events,
                    "SORTIE_LOST",
                    side=target.side,
                    sector=target.sector,
                    summary=f"CAP {cap_id} downed {target.role} {sortie_id}",
                    magnitude=1,
                )
            elif roll < CAP_HIT_MILLE:
                by_id[sortie_id] = sortie_hit(target)
                _event(
                    world,
                    events,
                    "AIR_CONTACT",
                    side=target.side,
                    sector=target.sector,
                    summary=f"CAP {cap_id} hit {target.role} {sortie_id}",
                )
    return [by_id[key] for key in sorted(by_id)]


def _advance(unit: Unit, world: WorldState, baked: BakedOntology) -> Unit:
    if unit.waypoint is None or unit.task not in MOVE_TASKS or unit.fuel == 0:
        return unit
    if unit.sector == unit.waypoint:
        done = "DEFEND" if unit.task in ("MOVE", "ATTACK") else "HOLD"
        return unit.model_copy(update={"task": done, "waypoint": None, "move_progress": 0})
    effect = world.terrain.effect(unit.sector)
    progress = unit.move_progress + march_speed(unit, effect.movement, baked)
    position = unit.sector
    fuel = unit.fuel
    while progress >= 1000 and position != unit.waypoint:
        nxt = position.step_toward(unit.waypoint)
        if not world.terrain.passable(nxt):
            break
        position = nxt
        progress -= 1000
        fuel = max(0, fuel - 2 * effect.fuel_burn // 1000)
    return unit.model_copy(
        update={
            "sector": position,
            "move_progress": progress,
            "fuel": fuel,
            "posture": "MOVING",
        }
    )


def step(world: WorldState, orders: Sequence[Order]) -> WorldState:
    """1틱(100ms) 진행. 아래 7단계 순서는 계약이다 — 바꾸면 replay 해시가 달라진다.

    P0 명령 수락(P0: validate_order) → P1 보급 → P2 통신 → P3 기동 → P4 화력
    → P5 탐지/목표 → P6 국면·종료 → P7 해시
    """
    tick = world.tick
    #: 핫패스의 유일한 온톨로지 출처 — 카탈로그 조회는 없다(I-11).
    baked = world.baked
    events: list[Event] = []
    units = {u.unit_id: u for u in world.units}
    jammers = list(world.jammers)
    sorties = list(world.sorties)
    air_pools = list(world.air_pools)
    naval = dict(world.naval_rounds)

    ctx = OrderContext(
        side="BLUE",
        phase=world.phase,
        tick=tick,
        units=world.units,
        formations=world.formations,
        human_locks=world.human_locks,
        naval_rounds=world.naval_rounds,
        air_pool=world.air_pool("BLUE"),
        terrain=world.terrain,
        baked=world.baked,
    )
    for order in sorted(orders, key=lambda o: (o.priority, o.order_id)):
        side_ctx = ctx.model_copy(
            update={
                "side": order.side,
                "naval_rounds": naval,
                "air_pool": next((p for p in air_pools if p.side == order.side), None),
                "units": tuple(units[k] for k in sorted(units)),
            }
        )
        verdict = validate_order(side_ctx, order)
        if not verdict.accepted:
            if verdict.reason in ("COMMS_SEVERED", "HUMAN_LOCK"):
                _event(
                    world,
                    events,
                    "COMMS_SEVERED",
                    side=order.side,
                    summary=f"order rejected: {verdict.reason}",
                )
            continue
        if isinstance(order, SortieOrder):
            pool = next((p for p in air_pools if p.side == order.side), None)
            if pool is not None:
                air_pools = [
                    pool.spend(order.role) if p.side == order.side else p for p in air_pools
                ]
        if isinstance(order, NavalGunfireOrder):
            naval[order.side] = max(0, naval.get(order.side, 0) - order.rounds)
        if isinstance(order, JamOrder):
            jammers.append(
                Jammer(
                    jammer_id=order.unit_id,
                    side=order.side,
                    sector=order.target,
                    radius=baked.jam_radius(),
                    strength=baked.jam_strength(),
                    expires_tick=tick + order.duration_ticks,
                )
            )
        units, sorties, new_events = _apply_order(
            order,
            units,
            sorties,
            world.model_copy(update={"units": tuple(units[k] for k in sorted(units))}),
            baked,
        )
        events.extend(new_events)

    # P1 보급 — 차단 피해 감소, 보급로 복구(공병 MSR_REPAIR 가속), 인접 부대 재보급
    supply = []
    for route in world.supply:
        repair = repair_bonus(baked, world.terrain, units, route)
        route = accrue_uptime(decay_interdiction(route, 1 + repair), tick)
        supply.append(route)
        for unit_id in sorted(units):
            unit = units[unit_id]
            if unit.side != route.side or route.status == "SEVERED" or not route.near(unit.sector):
                continue
            gain = scale(40, world.balance.ammo_gain_scale) * route.throughput // 1000
            units[unit_id] = unit.model_copy(
                update={
                    "ammo": min(1000, unit.ammo + gain),
                    "fuel": min(1000, unit.fuel + gain),
                    "suppression": max(0, unit.suppression - 10),
                    "morale": min(1000, unit.morale + 2),
                }
            )

    # P2 통신 — 재밍·능선 음영·AEW 중계 반영
    for unit_id in sorted(units):
        unit = units[unit_id]
        formation = world.formation(unit.formation_id)
        distance = unit.sector.chebyshev(formation.sector)
        jam = scale(
            max(
                (
                    j.strength
                    for j in jammers
                    if j.side != unit.side and j.affects(unit.sector, tick)
                ),
                default=0,
            ),
            world.balance.jam_scale,
        )
        relay = any(
            other.side == unit.side
            and other.kind == "RECON"
            and other.unit_id != unit.unit_id
            and other.alive
            and other.sector.chebyshev(unit.sector) <= 2
            for other in units.values()
        )
        outcome = resolve_comms(
            distance=distance,
            ridge_shadowed=ridge_shadow(unit.sector, formation.sector, world.terrain),
            jam_strength=jam,
            local_relay=relay,
            aew_up=aew_up(tuple(sorties), unit.side),
        )
        units[unit_id] = unit.model_copy(update={"comms": outcome.state})
    formations = tuple(
        f.model_copy(
            update={
                "sector": _centroid(tuple(units[u].sector for u in f.unit_ids if u in units)),
                "comms": worst_comms(tuple(units[u].comms for u in f.unit_ids if u in units)),
            }
        )
        for f in world.formations
    )

    # P3 기동 — 사기 붕괴 부대는 자력 후퇴한다
    for unit_id in sorted(units):
        unit = units[unit_id]
        if unit.morale < 150 and unit.task != "WITHDRAW":
            home = next((r.origin for r in supply if r.side == unit.side), unit.sector)
            unit = unit.model_copy(
                update={"task": "WITHDRAW", "waypoint": home, "posture": "WITHDRAWING"}
            )
        units[unit_id] = _advance(unit, world, baked)

    # P4 화력 — 직접사거리 교전. 결정적 난수로 피해를 계산한다
    for attacker_id in sorted(units):
        attacker = units[attacker_id]
        if not attacker.is_combat_effective():
            continue
        reach = fire_reach(baked, world.terrain, attacker, "DIRECT_FIRE")
        if reach == 0 or attacker.ammo < 5:
            continue
        targets = [
            units[d.unit_id]
            for d in units.values()
            if d.side != attacker.side
            and d.alive
            and attacker.sector.chebyshev(d.sector) <= reach
            and not ridge_shadow(attacker.sector, d.sector, world.terrain)
        ]
        if not targets:
            continue
        target = min(targets, key=lambda d: (d.strength, d.unit_id))
        damage = _damage(attacker, target, world, baked, "direct_fire")
        units[target.unit_id] = target.model_copy(
            update={
                "strength": max(0, target.strength - damage),
                "suppression": min(1000, target.suppression + world.balance.suppression_per_hit),
                "morale": max(
                    0,
                    target.morale
                    - scale(world.balance.morale_loss_per_hit, world.balance.morale_shock_scale),
                ),
            }
        )
        units[attacker_id] = attacker.model_copy(
            update={
                "ammo": max(
                    0,
                    attacker.ammo - baked.ammo_cost(attacker.kind, "DIRECT_FIRE"),
                ),
                "rounds_fired": attacker.rounds_fired + 1,
            }
        )
        if units[target.unit_id].strength == 0:
            _event(
                world,
                events,
                "LOSS",
                side=target.side,
                sector=target.sector,
                summary=f"{target.unit_id} destroyed",
            )

    # P4b 항공 — 연료 소모, RTB, SAM 대공 교전, CAP 요격
    sorties = [burn_fuel(s) for s in sorties]
    sorties = _air_engagement(world, units, sorties, events, baked)

    # P5 탐지·목표
    probe = world.model_copy(
        update={
            "units": tuple(units[k] for k in sorted(units)),
            "sorties": tuple(sorties),
            "jammers": tuple(jammers),
            "tick": tick,
        }
    )
    contacts = merge_contacts(world.contact_memory, update_contacts(probe), tick)
    objectives = []
    for obj in world.objectives:
        own = any(
            u.side == "BLUE" and u.alive and u.sector.chebyshev(obj.sector) <= 1
            for u in units.values()
        )
        enemy = any(
            u.side == "RED" and u.alive and u.sector.chebyshev(obj.sector) <= 1
            for u in units.values()
        )
        holder = "BLUE" if own and not enemy else ("RED" if enemy and not own else None)
        held = (
            obj.held_ticks + 1
            if holder == obj.holder and holder is not None
            else (1 if holder else 0)
        )
        # 점유가 흔들린 목표만 "점령 후 유지" 승리 대상이 된다(시작부터 방어군이 쥔 목표 제외).
        contested = obj.ever_contested or (holder != obj.holder and obj.holder is not None)
        objectives.append(
            obj.model_copy(
                update={"holder": holder, "held_ticks": held, "ever_contested": contested}
            )
        )

    # P6 국면 전환·종료
    phase = world.phase
    if phase == "H_HOUR" and tick + 1 >= world.beachhead_ticks:
        phase = "INLAND"
        naval = {"BLUE": 0, "RED": 0}
        supply = [r.model_copy(update={"mode": "ROAD"}) if r.side == "BLUE" else r for r in supply]
        _event(world, events, "PHASE_CHANGED", side=None, summary="beachhead → inland")
    hold_winner: Side | None = None
    for obj in objectives:
        if (
            obj.hold_victory
            and obj.ever_contested
            and obj.holder is not None
            and obj.required_hold_ticks > 0
            and obj.held_ticks >= obj.required_hold_ticks
        ):
            hold_winner = obj.holder
    alive_blue = any(u.side == "BLUE" and u.strength > 0 for u in units.values())
    alive_red = any(u.side == "RED" and u.strength > 0 for u in units.values())
    winner: Side | None = world.winner
    if phase != "ENDED" and (
        hold_winner is not None
        or tick + 1 >= world.time_limit_ticks
        or not alive_blue
        or not alive_red
    ):
        phase = "ENDED"
        score_blue = sum(o.weight * o.held_ticks for o in objectives if o.holder == "BLUE")
        score_red = sum(o.weight * o.held_ticks for o in objectives if o.holder == "RED")
        if hold_winner is not None:
            winner = hold_winner
        elif alive_blue and not alive_red:
            winner = "BLUE"  # 전멸 승리: 살아 있는 쪽이 이긴다(무승부보다 우선).
        elif alive_red and not alive_blue:
            winner = "RED"
        else:
            winner = (
                "BLUE" if score_blue > score_red else ("RED" if score_red > score_blue else None)
            )
        if hold_winner is not None:
            reason = "objective held"
        elif alive_blue and alive_red:
            reason = "score"
        else:
            reason = "annihilation"
        _event(
            world,
            events,
            "OBJECTIVE_CHANGED",
            side=winner,
            summary=f"match ended {score_blue}:{score_red} ({reason})",
            magnitude=abs(score_blue - score_red),
        )

    return world.model_copy(
        update={
            "tick": tick + 1,
            "units": tuple(units[k] for k in sorted(units)),
            "formations": formations,
            "supply": tuple(supply),
            "jammers": tuple(j for j in jammers if j.effective(tick + 1)),
            "sorties": tuple(sorties),
            "air_pools": tuple(air_pools),
            "naval_rounds": naval,
            "contact_memory": contacts,
            "objectives": tuple(objectives),
            "events": (world.events + tuple(events))[-200:],
            "phase": phase,
            "winner": winner,
        }
    )


def run_ticks(
    world: WorldState,
    bots: Mapping[Side, AgentAdapter],
    ticks: int,
    *,
    battalion_every: int = 10,
    commander_every: int = 100,
) -> tuple[WorldState, tuple[str, ...]]:
    """기준 하네스: LLM 없이 봇 두 개로 매치를 돌린다. 규칙·해시 검증용."""
    hashes: list[str] = []
    for _ in range(ticks):
        orders: list[Order] = []
        for side in ("BLUE", "RED"):
            bot = bots[side]
            if world.tick % commander_every == 0:
                orders.extend(bot.observe(build_snapshot(world, side, "COMMANDER")))
            if world.tick % battalion_every == 0:
                orders.extend(bot.observe(build_snapshot(world, side, "BATTALION")))
        world = step(world, orders)
        if world.tick % 100 == 0:
            hashes.append(world.state_hash())
        if world.phase == "ENDED":
            break
    return world, tuple(hashes)


def replay_orders(world: WorldState, log: Sequence[tuple[int, Order]], ticks: int) -> WorldState:
    """명령 로그만으로 같은 최종 상태에 도달하는지 확인하는 재생기 (리플레이 계약)."""
    ordered = list(log)
    for _ in range(ticks):
        due = [order for tick, order in ordered if tick == world.tick]
        world = step(world, due)
        if world.phase == "ENDED":
            break
    return world
