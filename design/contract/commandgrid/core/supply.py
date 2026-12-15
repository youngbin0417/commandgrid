from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .ids import Milli, Sector, Side, Tick

RouteStatus = Literal["OPEN", "DEGRADED", "SEVERED"]
SupplyMode = Literal["SEALIFT", "ROAD"]


class SupplySegment(BaseModel):
    """MSR의 한 구간. `a` → `b` 사이 도로/해상 구간."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    segment_id: str = Field(pattern=r"^seg-[a-z0-9-]{1,24}$")
    a: Sector
    b: Sector
    capacity: Milli = 900
    interdiction: Milli = 0

    @property
    def throughput(self) -> int:
        return self.capacity * (1000 - self.interdiction) // 1000


class SupplyRoute(BaseModel):
    """보급로. 해안 교두보 페이즈는 SEALIFT, 내륙 전환 후 ROAD(MSR)로 바뀐다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    route_id: str = Field(pattern=r"^msr-[a-z0-9-]{1,24}$")
    side: Side
    mode: SupplyMode
    origin: Sector
    destination: Sector
    segments: tuple[SupplySegment, ...]
    uptime_ticks: Tick = 0
    severed_since: Tick | None = None

    def segment(self, segment_id: str) -> SupplySegment | None:
        for seg in self.segments:
            if seg.segment_id == segment_id:
                return seg
        return None

    @property
    def throughput(self) -> int:
        if not self.segments:
            return 0
        return min(seg.throughput for seg in self.segments)

    @property
    def status(self) -> RouteStatus:
        value = self.throughput
        if value >= 600:
            return "OPEN"
        if value >= 200:
            return "DEGRADED"
        return "SEVERED"

    def near(self, s: Sector, radius: int = 1) -> bool:
        return any(
            s.chebyshev(seg.a) <= radius or s.chebyshev(seg.b) <= radius
            for seg in self.segments
        )


def add_interdiction(route: SupplyRoute, segment_id: str, amount: Milli) -> SupplyRoute:
    """적 포격·차단으로 구간 피해가 올라간다. 상한 1000."""
    segments = tuple(
        seg.model_copy(update={"interdiction": min(1000, seg.interdiction + amount)})
        if seg.segment_id == segment_id
        else seg
        for seg in route.segments
    )
    return route.model_copy(update={"segments": segments})


def decay_interdiction(route: SupplyRoute, amount: Milli = 5) -> SupplyRoute:
    """공병 복구·시간 경과로 피해가 줄어든다 (틱당 기본 5)."""
    segments = tuple(
        seg.model_copy(update={"interdiction": max(0, seg.interdiction - amount)})
        for seg in route.segments
    )
    return route.model_copy(update={"segments": segments})


def accrue_uptime(route: SupplyRoute, tick: Tick) -> SupplyRoute:
    """MSR 유지율 계산용 누적. SEVERED가 아닌 틱만 센다."""
    if route.status == "SEVERED":
        return route.model_copy(
            update={
                "severed_since": route.severed_since
                if route.severed_since is not None
                else tick
            }
        )
    return route.model_copy(
        update={"uptime_ticks": route.uptime_ticks + 1, "severed_since": None}
    )
