from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .ids import CommsState, FormationId, Milli, OrderId, Sector, Side, Tick, UnitId
from .terrain import TerrainMap, ridge_shadow

UnitKind = Literal[
    "INFANTRY",
    "ARMOR",
    "ARTILLERY",
    "RECON",
    "SAM",
    "ENGINEER",
    "SUPPLY",
    "EW",
    "MARINE",
]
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

#: 100틱(=10초)당 이동 가능 sector 수 * 1000. 지형 배율을 곱해 쓴다.
SPEED_PER_100_TICKS_MILLI: dict[UnitKind, int] = {
    "INFANTRY": 500,  # 1 sector / 20 s
    "ARMOR": 1250,  # 1 sector / 8 s
    "ARTILLERY": 400,  # 1 sector / 25 s
    "RECON": 1500,  # 1 sector / 6.7 s
    "SAM": 700,
    "ENGINEER": 400,
    "SUPPLY": 900,
    "EW": 700,
    "MARINE": 600,
}

#: 교전 시 기본 전투력 (고정소수점). 보급·사기·억제가 여기에 곱해진다.
BASE_POWER: dict[UnitKind, int] = {
    "INFANTRY": 700,
    "ARMOR": 1000,
    "ARTILLERY": 350,
    "RECON": 400,
    "SAM": 250,
    "ENGINEER": 300,
    "SUPPLY": 100,
    "EW": 150,
    "MARINE": 650,
}

#: 직접사거리(sector). 0이면 직접 교전을 하지 않는다.
DIRECT_RANGE: dict[UnitKind, int] = {
    "INFANTRY": 2,
    "ARMOR": 3,
    "ARTILLERY": 0,
    "RECON": 2,
    "SAM": 1,
    "ENGINEER": 1,
    "SUPPLY": 0,
    "EW": 0,
    "MARINE": 2,
}

#: 야포 지원사거리(sector). 이 밖의 표적에는 SupportFireOrder가 거부된다.
ARTILLERY_RANGE: int = 8

#: EW 재밍 사거리(sector). EW 부대는 이 거리 안의 섹터에만 재밍을 걸 수 있다.
#: 재머의 영향 반경(3)과는 별개다 — 사거리는 "어디에 걸 수 있나", 반경은 "얼마나 퍼지나"다.
JAM_RANGE: int = 6

#: 함포 사거리(sector). 함포는 오프맵 함대의 화력이라 해안선에서 거리를 잰다(§2.6).
NAVAL_RANGE: int = 8
#: 함포를 쏘는 해상 출발선의 x. 지도 서쪽 `x < 2`가 해역이다(§2.7 시나리오 ①).
NAVAL_GUNLINE_X: int = 1

#: 관측 사거리(sector). 지형 LOS 배율이 곱해진다.
SENSOR_RANGE: dict[UnitKind, int] = {
    "INFANTRY": 2,
    "ARMOR": 2,
    "ARTILLERY": 1,
    "RECON": 4,
    "SAM": 4,
    "ENGINEER": 1,
    "SUPPLY": 1,
    "EW": 3,
    "MARINE": 2,
}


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


def naval_in_range(target: Sector) -> bool:
    """함포 사거리 판정 — 해안선에서 NAVAL_RANGE 이내 섹터만 사격할 수 있다.

    함포는 상륙 페이즈의 오프맵 함대 화력이므로 지상 부대의 위치가 아니라 해안선에서 거리를
    잰다. 내륙으로 진출한 표적은 사거리 밖이고, 내륙 국면에서는 예산 자체가 0이 된다(§2.6).
    """
    return target.x <= NAVAL_GUNLINE_X + NAVAL_RANGE


def sight_reach(unit: Unit, terrain: TerrainMap | None = None) -> int:
    """관측 사거리(sector). 지형을 주면 지형대 LOS 배율을 곱한다."""
    if terrain is None:
        return SENSOR_RANGE[unit.kind]
    return max(1, SENSOR_RANGE[unit.kind] * terrain.effect(unit.sector).los // 1000)


def sector_visible(observer: Unit, target: Sector, terrain: TerrainMap | None = None) -> bool:
    """관측자가 그 섹터를 볼 수 있는가 — 센서 거리와 능선 음영.

    `terrain`이 없으면 거리만 본다(최소 컨텍스트). 관측자 판정은 지상 관측(`_visible_by_ground`)과
    함포 관측자 검증(`NavalGunfireOrder.spotter_id`)이 같은 규칙을 쓰도록 여기 한 곳에 둔다.
    """
    if not observer.alive:
        return False
    if observer.sector.chebyshev(target) > sight_reach(observer, terrain):
        return False
    return terrain is None or not ridge_shadow(observer.sector, target, terrain)


def unit_power(unit: Unit) -> int:
    """전투력 = 편성률 * 기본전투력 * 사기 * (1-억제) - 모두 정수 연산."""
    if not unit.alive:
        return 0
    morale_factor = 500 + unit.morale // 2  # 500..1000
    suppression_factor = 1000 - unit.suppression // 2  # 500..1000
    return (
        unit.strength * BASE_POWER[unit.kind] * morale_factor * suppression_factor // 1_000_000_000
    )


def march_speed(unit: Unit, movement_factor: int) -> int:
    """틱당 이동 진행도(0..1000 단위). 1000을 넘으면 1 sector 전진."""
    base = SPEED_PER_100_TICKS_MILLI[unit.kind]  # /100틱
    return max(1, base * movement_factor // 1000 // 100)
