from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .ids import CommsState, FormationId, Milli, OrderId, Sector, Side, Tick, UnitId
from .ontology import OntologyCatalog, UnitKind, unit_power_of
from .terrain import TerrainMap, ridge_shadow

Posture = Literal["IDLE", "MOVING", "DEFENDING", "SUPPORTING", "WITHDRAWING", "SUPPRESSED"]
Task = Literal[
    "HOLD",
    "MOVE",
    "ATTACK",
    "DEFEND",
    "WITHDRAW",
    "SUPPORT",
    "RESUPPLY",
    "RECON",
    "JAM",
]
Control = Literal["AI", "HUMAN"]


class Unit(BaseModel):
    """기동 단위(중대·포대급). 지휘는 소속 `Formation`(대대)을 통해 내려온다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    unit_id: UnitId
    formation_id: FormationId
    side: Side
    kind: UnitKind
    name: str = Field(default="", max_length=40)
    sector: Sector
    strength: Milli = 1000
    morale: Milli = 700
    ammo: Milli = 800
    fuel: Milli = 800
    suppression: Milli = 0
    posture: Posture = "IDLE"
    control: Control = "AI"
    comms: CommsState = "LINKED"
    task: Task = "HOLD"
    waypoint: Sector | None = None
    move_progress: Milli = 0
    last_order_id: OrderId | None = None
    rounds_fired: int = Field(default=0, ge=0)

    @property
    def alive(self) -> bool:
        return self.strength > 0

    def is_combat_effective(self) -> bool:
        return self.alive and self.morale > 150 and self.ammo > 0


class Formation(BaseModel):
    """대대급 편성. 부대장 AI 하나가 이 편성의 모든 Unit에 명령을 낸다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    formation_id: FormationId
    side: Side
    name: str = Field(default="", max_length=40)
    echelon: Literal["BATTALION"] = "BATTALION"
    sector: Sector
    unit_ids: tuple[UnitId, ...]
    comms: CommsState = "LINKED"
    intent_ref: str | None = None

    @model_validator(mode="after")
    def _check_units(self) -> Formation:
        if not self.unit_ids:
            raise ValueError("formation needs at least one unit")
        return self


class HumanLock(BaseModel):
    """인간이 직접 조종 중인 부대. 잠금이 풀릴 때까지 AI는 이 부대에 명령할 수 없다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    unit_id: UnitId
    side: Side
    since_tick: Tick
    until_tick: Tick
    by: Literal["HUMAN"] = "HUMAN"

    @model_validator(mode="after")
    def _check_window(self) -> HumanLock:
        if self.until_tick <= self.since_tick:
            raise ValueError("until_tick must be after since_tick")
        return self

    def active(self, tick: int) -> bool:
        return self.since_tick <= tick < self.until_tick


def naval_in_range(target: Sector, catalog: OntologyCatalog) -> bool:
    """함포 사거리 판정 — 해안선(`naval.gunline_x`)에서 함포 사거리 이내 섹터만 사격할 수 있다.

    함포는 상륙 페이즈의 오프맵 함대 화력이므로 지상 부대의 위치가 아니라 해안선에서 거리를
    잰다. 내륙으로 진출한 표적은 사거리 밖이고, 내륙 국면에서는 예산 자체가 0이 된다(§2.6).
    사거리·출발선은 카탈로그(`WPN-NAVAL-GUN`, `naval.gunline_x`)가 정한다.
    """
    return target.x <= catalog.naval.gunline_x + catalog.naval_range()


def sight_reach(unit: Unit, catalog: OntologyCatalog, terrain: TerrainMap | None = None) -> int:
    """관측 사거리(sector). 카탈로그의 병종 관측거리에 지형 LOS 배율을 곱한다."""
    base = catalog.sensor_range(unit.kind)
    if terrain is None:
        return base
    return max(1, base * terrain.effect(unit.sector).los // 1000)


def sector_visible(
    observer: Unit,
    target: Sector,
    catalog: OntologyCatalog,
    terrain: TerrainMap | None = None,
) -> bool:
    """관측자가 그 섹터를 볼 수 있는가 — 센서 거리와 능선 음영.

    `terrain`이 없으면 거리만 본다(최소 컨텍스트). 관측자 판정은 지상 관측(`_visible_by_ground`)과
    함포 관측자 검증(`NavalGunfireOrder.spotter_id`)이 같은 규칙을 쓰도록 여기 한 곳에 둔다.
    """
    if not observer.alive:
        return False
    if observer.sector.chebyshev(target) > sight_reach(observer, catalog, terrain):
        return False
    return terrain is None or not ridge_shadow(observer.sector, target, terrain)


def unit_power(unit: Unit, catalog: OntologyCatalog) -> int:
    """전투력 = 편성률 * (카탈로그 기본전투력) * 사기 * (1-억제) - 모두 정수 연산."""
    if not unit.alive:
        return 0
    return unit_power_of(
        unit.strength, unit.morale, unit.suppression, catalog.base_power(unit.kind)
    )


def march_speed(unit: Unit, movement_factor: int, catalog: OntologyCatalog) -> int:
    """틱당 이동 진행도(0..1000 단위). 1000을 넘으면 1 sector 전진."""
    base = catalog.speed(unit.kind)  # /100틱
    return max(1, base * movement_factor // 1000 // 100)
