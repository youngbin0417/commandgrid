from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .ids import GRID_H, GRID_W, Factor, Milli, Sector

Band = Literal["COASTAL", "VALLEY_ROAD", "RIDGE"]


class BandEffect(BaseModel):
    """지형대별 고정 계수. 모두 1/1000 고정소수점."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    movement: Factor  # 이동 속도 배율 (1000 = 기준)
    cover: Milli  # 피해 감소
    los: Factor  # 관측 사거리 배율
    comms_loss: int = Field(ge=0, le=1000)  # 통신 감쇠 가산점
    artillery_vuln: Factor  # 포격 피해 배율
    fuel_burn: Factor  # 기동 연료 소모 배율


BAND_EFFECTS: dict[Band, BandEffect] = {
    "COASTAL": BandEffect(
        movement=1000,
        cover=200,
        los=900,
        comms_loss=0,
        artillery_vuln=1200,
        fuel_burn=1000,
    ),
    "VALLEY_ROAD": BandEffect(
        movement=1600,
        cover=100,
        los=800,
        comms_loss=100,
        artillery_vuln=1400,
        fuel_burn=900,
    ),
    "RIDGE": BandEffect(
        movement=500,
        cover=500,
        los=1500,
        comms_loss=400,
        artillery_vuln=800,
        fuel_burn=1500,
    ),
}


class TerrainCell(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    band: Band
    elevation: int = Field(ge=0, le=3)  # 0 해수면, 3 최고 능선
    road: bool = False
    passable: bool = True
    supply_node: str | None = None

    @property
    def effect(self) -> BandEffect:
        return BAND_EFFECTS[self.band]


class TerrainMap(BaseModel):
    """행 우선(row-major) 고정 격자. `cells[y * GRID_W + x]`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    width: Literal[32] = GRID_W
    height: Literal[20] = GRID_H
    cells: tuple[TerrainCell, ...]

    @model_validator(mode="after")
    def _check_size(self) -> TerrainMap:
        if len(self.cells) != self.width * self.height:
            raise ValueError(f"cells must have {self.width * self.height} entries")
        return self

    def cell(self, s: Sector) -> TerrainCell:
        return self.cells[s.y * self.width + s.x]

    def effect(self, s: Sector) -> BandEffect:
        return self.cell(s).effect

    def passable(self, s: Sector) -> bool:
        return self.cell(s).passable

    def static_hash(self) -> str:
        payload = [c.model_dump(mode="json") for c in self.cells]
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.blake2b(blob.encode(), digest_size=8).hexdigest()


def ridge_shadow(observer: Sector, target: Sector, terrain: TerrainMap) -> bool:
    """관측자와 표적 사이에 관측자보다 높은 능선이 끼어 LOS/통신이 막히는가.

    Bresenham 없이 정수 보간으로 8점 샘플. 표적 자체는 판정에서 제외한다.
    """
    steps = max(abs(target.x - observer.x), abs(target.y - observer.y))
    if steps <= 1:
        return False
    obs_elev = terrain.cell(observer).elevation
    for i in range(1, steps):
        x = observer.x + (target.x - observer.x) * i // steps
        y = observer.y + (target.y - observer.y) * i // steps
        mid = Sector(x=x, y=y)
        cell = terrain.cell(mid)
        if cell.band == "RIDGE" and cell.elevation > obs_elev:
            return True
    return False
