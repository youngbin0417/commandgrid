from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SkipValidation

from .air import AirControl, Sortie, SortieRole, aew_up
from .bake import BakedOntology
from .ids import CommsState, FormationId, ObjectiveId, Sector, Side, Tick, UnitId
from .intent import CommanderIntent
from .ontology import OntologyCatalog, UnitKind
from .orders import max_orders_for
from .supply import RouteStatus, SupplyMode
from .terrain import TerrainMap
from .units import Unit, sector_visible
from .world import ContactRecord, WorldState

Role = Literal["COMMANDER", "BATTALION", "SORTIE"]
#: 기본 매치의 좌석 스펙(§4.1). 좌석 스펙 오버라이드가 없을 때 쓰는 값이다.
DEFAULT_VALID_TICKS: dict[Role, int] = {"COMMANDER": 150, "BATTALION": 10, "SORTIE": 10}
CONTACT_MEMORY_TICKS: int = 900


class UnitView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    unit_id: UnitId
    name: str = ""
    kind: UnitKind
    formation_id: FormationId
    sector: Sector
    strength: int = Field(ge=0, le=1000)
    morale: int = Field(ge=0, le=1000)
    ammo: int = Field(ge=0, le=1000)
    fuel: int = Field(ge=0, le=1000)
    suppression: int = Field(ge=0, le=1000)
    posture: str
    task: str
    comms: CommsState
    waypoint: Sector | None = None


class Contact(BaseModel):
    """적 접촉은 좌표가 아니라 '추정 sector + 불확실성'으로만 준다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    track_id: str = Field(pattern=r"^T-\d{3}$")
    kind_guess: UnitKind | None = None
    sector_estimate: Sector
    uncertainty: int = Field(default=0, ge=0, le=3)
    confidence: int = Field(default=900, ge=0, le=1000)
    age_ticks: Tick = 0


class FormationView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    formation_id: FormationId
    name: str = ""
    sector: Sector
    comms: CommsState
    unit_count: int = Field(ge=0)


class SupplyView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    route_id: str
    mode: SupplyMode
    status: RouteStatus
    throughput: int = Field(ge=0, le=1000)
    uptime_ratio_milli: int = Field(ge=0, le=1000)


class AirReady(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: SortieRole
    ready: int = Field(ge=0, le=20)


class AirView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    aew_up: bool = False
    ready: tuple[AirReady, ...] = ()
    own_airspace: tuple[tuple[Sector, AirControl], ...] = ()
    sam_threat_sectors: tuple[Sector, ...] = ()
    sorties_on_station: int = Field(default=0, ge=0)


class ObjectiveView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    objective_id: ObjectiveId
    name: str
    sector: Sector
    weight: int = Field(ge=1, le=5)
    status: Literal["OWN", "ENEMY", "CONTESTED", "UNKNOWN"] = "UNKNOWN"
    held_ticks: int = 0


class EventView(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    tick: Tick
    kind: str
    sector: Sector | None = None
    summary: str = ""


class FogOfWarSnapshot(BaseModel):
    """어댑터가 보는 유일한 세계. 적의 정확한 상태는 여기에 없다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    snapshot_id: str = Field(pattern=r"^snap-\d{6}-[A-Z]{3,10}$")
    protocol_version: Literal[1] = 1
    side: Side
    role: Role
    formation_id: FormationId | None = None
    tick: Tick
    phase: Literal["H_HOUR", "INLAND", "ENDED"] = "H_HOUR"
    valid_until_tick: Tick
    static_context_id: str
    own_units: tuple[UnitView, ...]
    contacts: tuple[Contact, ...]
    formations: tuple[FormationView, ...]
    intent: CommanderIntent | None = None
    intent_age_ticks: Tick = 0
    supply: tuple[SupplyView, ...] = ()
    air: AirView = AirView()
    objectives: tuple[ObjectiveView, ...] = ()
    events: tuple[EventView, ...] = ()
    human_controlled: tuple[UnitId, ...] = ()
    #: 좌석 스펙이 정한 허용 명령(최대 11종)과 1회 응답 상한(≤12). 기본값은 역할 계약이다.
    allowed_orders: tuple[str, ...] = Field(default=(), max_length=11)
    max_orders: int = Field(default=4, ge=1, le=12)
    #: 온톨로지 카탈로그. **직렬화하지 않는다**(`exclude=True`). 어댑터는 이 객체로 정적 prefix의
    #: 온톨로지 요약을 만든다.
    ontology: SkipValidation[OntologyCatalog | None] = Field(default=None, exclude=True)
    #: 컴파일된 정수 테이블. 어댑터가 사거리·능력을 스스로 판단할 때 쓴다(직렬화 제외).
    baked: SkipValidation[BakedOntology | None] = Field(default=None, exclude=True, repr=False)

    def payload(self) -> str:
        """프롬프트에 그대로 넣는 압축 JSON. snapshot_id는 빼서 캐시 키를 안정시킨다."""
        data = self.model_dump(mode="json", exclude={"snapshot_id"})
        return json.dumps(data, sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.blake2b(self.payload().encode(), digest_size=8).hexdigest()

    def token_estimate(self) -> int:
        return len(self.payload()) // 4


def _visible_by_ground(
    observer: Unit, enemy: Unit, baked: BakedOntology, terrain: TerrainMap
) -> bool:
    """지상 관측 — 판정은 bake 테이블만 본다(카탈로그 조회 0, I-11).

    테이블·지형은 **호출자가 한 번만 꺼내** 넘긴다. 쌍마다 `world.baked` 같은 프로퍼티를 다시
    읽으면 유닛² 만큼 비싸진다(관측은 틱마다 180쌍이다).
    """
    return sector_visible(observer, enemy.sector, baked, terrain)


def _visible_by_air(sortie: Sortie, enemy: Unit) -> bool:
    """ISR·AEW는 능선 너머도 본다(지형 음영 무시). CAP/CAS는 근접 관측만."""
    return sortie.effective and sortie.sector.chebyshev(enemy.sector) <= sortie.sensor_radius


def update_contacts(world: WorldState) -> tuple[ContactRecord, ...]:
    """탐지 결과를 관측 측별 기억으로 환산한다. 순수 함수 — 새 튜플을 돌려준다."""
    fresh: list[ContactRecord] = []
    baked = world.baked
    terrain = world.terrain
    for side in ("BLUE", "RED"):
        enemies = [u for u in world.units if u.side != side and u.alive]
        observers = [u for u in world.units if u.side == side and u.alive]
        air = [s for s in world.sorties if s.side == side]
        for enemy in enemies:
            seen = any(_visible_by_ground(o, enemy, baked, terrain) for o in observers) or any(
                _visible_by_air(s, enemy) for s in air
            )
            if not seen:
                continue
            fresh.append(
                ContactRecord(
                    observer_side=side,
                    enemy_unit_id=enemy.unit_id,
                    kind=enemy.kind,
                    sector=enemy.sector,
                    last_seen_tick=world.tick,
                    confidence=900,
                )
            )
    return tuple(fresh)


def merge_contacts(
    old: tuple[ContactRecord, ...], fresh: tuple[ContactRecord, ...], tick: int
) -> tuple[ContactRecord, ...]:
    """최신 관측이 같은 적에 대해 있으면 교체, 없으면 기억을 유지(오래되면 버린다)."""
    merged: dict[tuple[str, str], ContactRecord] = {}
    for record in old:
        if tick - record.last_seen_tick <= CONTACT_MEMORY_TICKS:
            merged[(record.observer_side, record.enemy_unit_id)] = record
    for record in fresh:
        merged[(record.observer_side, record.enemy_unit_id)] = record
    return tuple(merged[key] for key in sorted(merged))


def _contact_views(world: WorldState, side: Side) -> tuple[Contact, ...]:
    views: list[Contact] = []
    records = sorted(
        (r for r in world.contact_memory if r.observer_side == side),
        key=lambda r: (r.last_seen_tick, r.enemy_unit_id),
        reverse=True,
    )
    for index, record in enumerate(records[:24]):
        age = max(0, world.tick - record.last_seen_tick)
        uncertainty = min(3, age // 150)
        views.append(
            Contact(
                track_id=f"T-{index + 1:03d}",
                kind_guess=record.kind if uncertainty < 2 else None,
                sector_estimate=record.sector,
                uncertainty=uncertainty,
                confidence=max(200, record.confidence - 50 * uncertainty),
                age_ticks=age,
            )
        )
    return tuple(views)


def _supply_views(world: WorldState, side: Side) -> tuple[SupplyView, ...]:
    route = world.route_of(side)
    if route is None:
        return ()
    elapsed = max(1, world.tick)
    return (
        SupplyView(
            route_id=route.route_id,
            mode=route.mode,
            status=route.status,
            throughput=route.throughput,
            uptime_ratio_milli=min(1000, route.uptime_ticks * 1000 // elapsed),
        ),
    )


def _air_view(world: WorldState, side: Side) -> AirView:
    pool = world.air_pool(side)
    ready = tuple(
        AirReady(role=role, ready=n) for role, n in sorted((pool.ready if pool else {}).items())
    )
    own_cells = tuple(
        (cell.sector, cell.control) for cell in world.airspace if cell.control == "OWN"
    )
    sams = tuple(
        r.sector for r in world.contact_memory if r.observer_side == side and r.kind == "SAM"
    )
    on_station = sum(1 for s in world.sorties if s.side == side and s.effective)
    return AirView(
        aew_up=aew_up(world.sorties, side),
        ready=ready,
        own_airspace=own_cells,
        sam_threat_sectors=sams,
        sorties_on_station=on_station,
    )


def _objective_views(world: WorldState, side: Side) -> tuple[ObjectiveView, ...]:
    views: list[ObjectiveView] = []
    for obj in world.objectives:
        if obj.holder == side:
            status: Literal["OWN", "ENEMY", "CONTESTED", "UNKNOWN"] = "OWN"
        elif obj.holder is not None:
            near = any(
                r.observer_side == side and r.sector.chebyshev(obj.sector) <= 2
                for r in world.contact_memory
            )
            status = "ENEMY" if near else "UNKNOWN"
        else:
            contested = any(u.alive and u.sector.chebyshev(obj.sector) <= 1 for u in world.units)
            status = "CONTESTED" if contested else "UNKNOWN"
        views.append(
            ObjectiveView(
                objective_id=obj.objective_id,
                name=obj.name,
                sector=obj.sector,
                weight=obj.weight,
                status=status,
                held_ticks=obj.held_ticks,
            )
        )
    return tuple(views)


def _role_orders(role: Role) -> tuple[str, ...]:
    if role == "COMMANDER":
        return ("sortie", "naval_gunfire", "attack", "defend", "support_fire")
    if role == "SORTIE":
        return ("sortie",)
    return (
        "move",
        "attack",
        "defend",
        "support_fire",
        "resupply",
        "recon",
        "jam",
        "withdraw",
        "hold",
    )


def build_snapshot(
    world: WorldState,
    side: Side,
    role: Role,
    *,
    formation_id: str | None = None,
    event_limit: int = 12,
    allowed_orders: tuple[str, ...] | None = None,
    max_orders: int | None = None,
    valid_ticks: int | None = None,
) -> FogOfWarSnapshot:
    """관측 생성. 이 함수 밖에서는 어댑터에 세계를 넘기지 않는다.

    좌석 스펙 오버라이드(K-4, §4.1): `allowed_orders`·`max_orders`·`valid_ticks`를 주면 역할
    기본값을 **덮어쓴다**. 기본값은 오늘 값 그대로이므로 기존 룰봇·기본 매치 동작은 바뀌지 않는다.
    """
    orders = _role_orders(role) if allowed_orders is None else allowed_orders
    cap = max_orders_for(role) if max_orders is None else max_orders
    valid = DEFAULT_VALID_TICKS[role] if valid_ticks is None else valid_ticks
    own = [
        u for u in world.units_of(side) if formation_id is None or u.formation_id == formation_id
    ]
    intent = world.intent_of(side)
    views = tuple(
        FormationView(
            formation_id=f.formation_id,
            name=f.name,
            sector=f.sector,
            comms=f.comms,
            unit_count=sum(1 for u in world.units_of(side) if u.formation_id == f.formation_id),
        )
        for f in world.formations
        if f.side == side
    )
    visible_events = [
        e for e in world.events if (e.side == side or e.side is None) and world.tick - e.tick <= 300
    ][-event_limit:]
    locks = tuple(
        lock.unit_id for lock in world.human_locks if lock.side == side and lock.active(world.tick)
    )
    return FogOfWarSnapshot(
        snapshot_id=f"snap-{world.tick:06d}-{side}",
        side=side,
        role=role,
        formation_id=formation_id,
        tick=world.tick,
        phase=world.phase,
        valid_until_tick=world.tick + valid,
        static_context_id=world.static_context_id(),
        own_units=tuple(
            UnitView(
                unit_id=u.unit_id,
                name=u.name,
                kind=u.kind,
                formation_id=u.formation_id,
                sector=u.sector,
                strength=u.strength,
                morale=u.morale,
                ammo=u.ammo,
                fuel=u.fuel,
                suppression=u.suppression,
                posture=u.posture,
                task=u.task,
                comms=u.comms,
                waypoint=u.waypoint,
            )
            for u in own
        ),
        contacts=_contact_views(world, side),
        formations=views,
        intent=intent,
        intent_age_ticks=0 if intent is None else max(0, world.tick - intent.issued_at_tick),
        supply=_supply_views(world, side),
        air=_air_view(world, side),
        objectives=_objective_views(world, side),
        events=tuple(
            EventView(tick=e.tick, kind=e.kind, sector=e.sector, summary=e.summary)
            for e in visible_events
        ),
        human_controlled=locks,
        allowed_orders=orders,
        max_orders=cap,
        ontology=world.ontology,
        baked=world.baked,
    )
