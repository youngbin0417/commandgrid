from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

PROTOCOL_VERSION: int = 1
TICK_MS: int = 100
TICKS_PER_SECOND: int = 1000 // TICK_MS

Side = Literal["BLUE", "RED"]
Milli = Annotated[int, Field(ge=0, le=1000)]
Factor = Annotated[int, Field(ge=0, le=5000)]
Tick = Annotated[int, Field(ge=0)]
CommsState = Literal["LINKED", "DEGRADED", "SEVERED"]

UnitId = Annotated[str, Field(pattern=r"^(BLU|RED)-[A-Z]{2,4}-\d{3}$")]
FormationId = Annotated[str, Field(pattern=r"^(BLU|RED)-FMN-\d{2}$")]
SortieId = Annotated[str, Field(pattern=r"^(BLU|RED)-AIR-\d{3}$")]
OrderId = Annotated[str, Field(pattern=r"^ord-\d{6}-\d{3}$")]
IntentId = Annotated[str, Field(pattern=r"^int-\d{6}-\d{3}$")]
ObjectiveId = Annotated[str, Field(pattern=r"^OBJ-[A-Z]{2}-\d{2}$")]

GRID_W: int = 32
GRID_H: int = 20
SECTOR_M: int = 500  # 32 x 20 sectors = 16 km x 10 km


class Sector(BaseModel):
    """전장 격자 좌표. 1 sector = 500 m. 지상 기동·탐지·사거리의 단위."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    x: int = Field(ge=0, lt=GRID_W)
    y: int = Field(ge=0, lt=GRID_H)

    def key(self) -> str:
        return f"{self.x},{self.y}"

    def chebyshev(self, other: Sector) -> int:
        return max(abs(self.x - other.x), abs(self.y - other.y))

    def manhattan(self, other: Sector) -> int:
        return abs(self.x - other.x) + abs(self.y - other.y)

    def step_toward(self, other: Sector) -> Sector:
        """한 sector 전진. 축 우선순위 x → y (결정적)."""
        dx = (other.x > self.x) - (other.x < self.x)
        dy = (other.y > self.y) - (other.y < self.y)
        if dx != 0:
            return Sector(x=self.x + dx, y=self.y)
        if dy != 0:
            return Sector(x=self.x, y=self.y + dy)
        return self


def sector(x: int, y: int) -> Sector:
    return Sector(x=x, y=y)


def parse_sector(key: str) -> Sector:
    xs, ys = key.split(",", 1)
    return Sector(x=int(xs), y=int(ys))
