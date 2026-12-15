from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .ids import Milli, Sector, Side, SortieId, Tick

SortieRole = Literal["ISR", "AEW", "CAP", "CAS"]
SortieState = Literal["READY", "ON_STATION", "RTB", "LOST"]
AirControl = Literal["OWN", "CONTESTED", "ENEMY"]

#: 역할별 센서 반경(sector). ISR은 산악 음영을 무시한다.
SENSOR_RADIUS: dict[SortieRole, int] = {"ISR": 5, "AEW": 8, "CAP": 3, "CAS": 2}

#: 체공 한계(틱). 10초 = 100틱.
MAX_STATION_TICKS: dict[SortieRole, int] = {
    "ISR": 600,
    "AEW": 1200,
    "CAP": 300,
    "CAS": 180,
}

#: 출격 1회당 소티 예산(경기 전체).
SORTIE_BUDGET: dict[SortieRole, int] = {"ISR": 4, "AEW": 2, "CAP": 6, "CAS": 4}

FUEL_RTB_THRESHOLD: int = 250

#: SAM 대공 교전 — 사거리(sector)와 매 틱 확률(1/1000).
#: 소티에는 HP가 없으므로 "피격"은 임무 중단(RTB)·연료 손실로, "격추"는 `LOST`로 나타난다.
SAM_ENGAGE_RANGE: int = 4
SAM_KILL_MILLE: int = 4
SAM_HIT_MILLE: int = 12
#: 적 SEAD 소티가 제압 중인 SAM은 사격 효율이 떨어진다(§2.5 SEAD 연동).
SAM_SUPPRESSED_KILL_MILLE: int = 1
SAM_SUPPRESSED_HIT_MILLE: int = 5
#: 피격 1회당 연료 손실.
HIT_FUEL_PENALTY: int = 100

#: CAP 요격 — 사거리(sector)와 매 틱 확률(1/1000).
CAP_INTERCEPT_RANGE: int = SENSOR_RADIUS["CAP"]
CAP_KILL_MILLE: int = 8
CAP_HIT_MILLE: int = 12
#: CAP이 요격하는 역할. CAP끼리의 공중전은 모델링하지 않는다(§2.5).
CAP_TARGET_ROLES: tuple[SortieRole, ...] = ("ISR", "AEW", "CAS")


class Sortie(BaseModel):
    """섹터 기반 항공 소티. 물리 공중전 대신 체공·연료·격추 판정만 둔다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    sortie_id: SortieId
    side: Side
    role: SortieRole
    sector: Sector
    state: SortieState = "ON_STATION"
    fuel: Milli = 1000
    station_ticks: Tick = 0
    kills: int = Field(default=0, ge=0)
    mission: Literal["STATION", "RECON", "INTERCEPT", "CAS", "SEAD"] = "STATION"

    @property
    def sensor_radius(self) -> int:
        return SENSOR_RADIUS[self.role]

    @property
    def max_station_ticks(self) -> int:
        return MAX_STATION_TICKS[self.role]

    @property
    def effective(self) -> bool:
        return self.state == "ON_STATION" and self.fuel > 0


class AirPool(BaseModel):
    """진영의 출격 가능 기체 수와 재출격 대기."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    side: Side
    ready: dict[SortieRole, int]
    used: dict[SortieRole, int] = Field(default_factory=dict)
    turnaround_ticks: int = Field(default=900, ge=0)

    def available(self, role: SortieRole) -> int:
        return self.ready.get(role, 0)

    def spend(self, role: SortieRole) -> AirPool:
        if self.available(role) <= 0:
            raise ValueError(f"no {role} airframe ready")
        ready = dict(self.ready)
        used = dict(self.used)
        ready[role] = ready[role] - 1
        used[role] = used.get(role, 0) + 1
        return self.model_copy(update={"ready": ready, "used": used})


class AirspaceCell(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sector: Sector
    control: AirControl = "CONTESTED"


def aew_up(sorties: tuple[Sortie, ...], side: Side) -> bool:
    """AEW&C가 한 대라도 체공 중이면 통신 중계가 살아 있다."""
    return any(s.side == side and s.role == "AEW" and s.effective for s in sorties)


def air_control_at(airspace: tuple[AirspaceCell, ...], target: Sector) -> AirControl:
    for cell in airspace:
        if cell.sector == target:
            return cell.control
    return "CONTESTED"


def burn_fuel(sortie: Sortie) -> Sortie:
    """틱당 연료 1. 연료가 임계 이하면 RTB로 전환한다."""
    fuel = max(0, sortie.fuel - 1)
    if fuel <= FUEL_RTB_THRESHOLD and sortie.state == "ON_STATION":
        return sortie.model_copy(update={"fuel": fuel, "state": "RTB"})
    return sortie.model_copy(update={"fuel": fuel})


def sam_suppressed(sorties: tuple[Sortie, ...], *, sam_side: Side, sector: Sector) -> bool:
    """적 SEAD 소티가 SAM 사거리 안에 있는가 — 제압 상태면 격추·피격 확률이 낮아진다."""
    return any(
        s.side != sam_side
        and s.mission == "SEAD"
        and s.effective
        and s.sector.chebyshev(sector) <= SAM_ENGAGE_RANGE
        for s in sorties
    )


def sam_chances(suppressed: bool) -> tuple[int, int]:
    """SAM의 매 틱 (격추, 피격) 확률(1/1000). SEAD 제압 중이면 둘 다 낮아진다."""
    if suppressed:
        return SAM_SUPPRESSED_KILL_MILLE, SAM_SUPPRESSED_HIT_MILLE
    return SAM_KILL_MILLE, SAM_HIT_MILLE


def sortie_hit(sortie: Sortie) -> Sortie:
    """피격 — 연료를 잃고 임무를 중단해 RTB로 돌아선다(AEW 중계도 그 순간 끊긴다)."""
    return sortie.model_copy(
        update={"fuel": max(0, sortie.fuel - HIT_FUEL_PENALTY), "state": "RTB"}
    )


def sortie_downed(sortie: Sortie) -> Sortie:
    """격추 — `LOST`. 재출격은 새 기체 예산을 쓴다."""
    return sortie.model_copy(update={"state": "LOST", "fuel": 0})
