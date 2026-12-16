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
#: 유닛 행의 열 순서(설계 §7.3 L1d). payload는 **열 지향**이다 — 필드 이름이 행마다
#: 반복되지 않는다. `unit_id`가 첫 열이라는 것이 계약이고, 빠진 열은 `"fields"` 목록에 없다.
UNIT_ROW_FIELDS: tuple[str, ...] = (
    "unit_id",
    "name",
    "kind",
    "sector",
    "strength",
    "morale",
    "ammo",
    "fuel",
    "suppression",
    "posture",
    "task",
    "comms",
    "formation_id",
    "waypoint",
)


def estimate_tokens(text: str) -> int:
    """프롬프트 토큰 추정 — `ceil(utf8_bytes / 4)`(설계 §7.2).

    문자 수로 세면 한국어가 과소평가된다(UTF-8에서 한글은 1자 = 3바이트). 추정과 상한 판정은
    **한 곳**(`harness/prompt_budget.py`)만 하고, 이 함수가 그 식의 유일한 정의다.
    """
    return -(-len(text.encode()) // 4)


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
        """프롬프트에 그대로 넣는 압축 JSON. snapshot_id는 빼서 캐시 키를 안정시킨다.

        설계 §7.3의 **L1a·L1c·L1d를 조립 시점에 이미 적용**한다(항상 켜짐, 순수 함수).

        - **L1a**: `air.own_airspace`의 셀 나열 → 같은 통제의 연속 셀을 **직사각형 런**
          `[x0, y0, x1, y1, control]`으로 접는다. 정보 손실 0(50셀 = 사각형 1개).
        - **L1c**: `{x, y}` 섹터 → `[x, y]` (모든 섹터, 어느 깊이에서든).
        - **L1d**: 유닛 행을 **열 지향 표**로 낸다(`{"fields": [...], "rows": [[...]]}`) —
          필드 이름을 행마다 반복하지 않는다. 열 순서는 `UNIT_ROW_FIELDS`다.

        경기 중 같은 세계 → 같은 바이트다(캐시·digest·결정론의 전제).
        """
        data = self.model_dump(mode="json", exclude={"snapshot_id", "own_units"})
        data["own_units"] = _unit_table(self.own_units)
        air = data.get("air")
        if isinstance(air, dict):
            air["own_airspace"] = _air_rect_runs(self.air.own_airspace)
        return json.dumps(_compact(data), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.blake2b(self.payload().encode(), digest_size=8).hexdigest()

    def token_estimate(self) -> int:
        return estimate_tokens(self.payload())


def _compact(value: object) -> object:
    """L1c — `{x, y}` 섹터를 `[x, y]`로 접는다. 그 모양의 딕셔너리는 섹터뿐이다.

    키 순서는 호출자가 이미 고정했고(`sort_keys=True`), 이 함수는 모양만 바꾼다.
    """
    if isinstance(value, dict):
        if set(value) == {"x", "y"}:
            return [value["x"], value["y"]]
        return {key: _compact(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_compact(item) for item in value]
    return value


def _unit_table(units: tuple[UnitView, ...]) -> dict[str, object]:
    """L1d — 유닛 행을 열 지향 표로. 열 순서는 `UNIT_ROW_FIELDS`, 값은 `model_dump`와 같은 JSON 값.

    모든 행이 같은 `formation_id`를 가지면 그 열은 **표 머리에서 한 번**만 말한다(행마다 15자를
    반복하지 않는다). 제대가 둘 이상인 COP에서는 열이 그대로 남는다.
    """
    fields = list(UNIT_ROW_FIELDS)
    dumped = [unit.model_dump(mode="json") for unit in units]
    formations = {row["formation_id"] for row in dumped}
    if len(formations) == 1 and "formation_id" in fields:
        fields.remove("formation_id")
    table: dict[str, object] = {
        "fields": fields,
        "rows": [[row[field] for field in fields] for row in dumped],
    }
    if len(formations) == 1 and dumped:
        # 빠진 열의 값은 표 머리에 한 번 적는다 — 정보 손실 0.
        table["formation_id"] = next(iter(formations))
    return table


def _air_rect_runs(cells: tuple[tuple[Sector, AirControl], ...]) -> list[list[object]]:
    """L1a — 같은 통제의 연속 셀을 직사각형 런으로 접는다(§7.3).

    결정론: 앵커는 `(y, x)` 오름차순으로 고르고, x로 먼저 늘린 뒤 그 폭 전체가 같은 통제인 동안
    y로 늘린다. 같은 셀 집합이면 언제나 같은 런 목록이 나온다.
    """
    grid = {(sector.x, sector.y): control for sector, control in cells}
    used: set[tuple[int, int]] = set()
    runs: list[list[object]] = []
    for x0, y0 in sorted(grid, key=lambda point: (point[1], point[0])):
        if (x0, y0) in used:
            continue
        control = grid[(x0, y0)]
        x1 = x0
        while (x1 + 1, y0) in grid and grid[(x1 + 1, y0)] == control and (x1 + 1, y0) not in used:
            x1 += 1
        y1 = y0
        while all(
            (x, y1 + 1) in grid and grid[(x, y1 + 1)] == control and (x, y1 + 1) not in used
            for x in range(x0, x1 + 1)
        ):
            y1 += 1
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                used.add((x, y))
        runs.append([x0, y0, x1, y1, control])
    return runs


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
