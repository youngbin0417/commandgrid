from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .ids import CommsState, Milli, Sector, Side, Tick, UnitId

#: 통신 품질 임계값 (손실 점수). 이 값은 계약이다 — 바꾸면 replay 비교가 깨진다.
LINKED_MAX: int = 500
DEGRADED_MAX: int = 850

#: AEW&C 중계가 유효한 최대 거리(sector).
AEW_RELAY_RANGE: int = 12


class Jammer(BaseModel):
    """전자전 재밍 플랫폼. 반경 내 부대의 통신 손실에 strength를 그대로 더한다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    jammer_id: UnitId  # EW 중대의 unit_id
    side: Side
    sector: Sector
    radius: int = Field(default=3, ge=1, le=4)
    strength: Milli = 700
    band: Literal["VHF", "UHF", "SAT"] = "VHF"
    active: bool = True
    expires_tick: Tick = 0  # 0 = 시나리오 고정 재머, 그 외에는 이 틱까지만 유효

    def effective(self, tick: int) -> bool:
        return self.active and (self.expires_tick == 0 or tick < self.expires_tick)

    def affects(self, target: Sector, tick: int = 0) -> bool:
        return self.effective(tick) and self.sector.chebyshev(target) <= self.radius


class CommsOutcome(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    state: CommsState
    delay_ticks: int = Field(ge=0, le=20)
    loss: int = Field(ge=0, le=2000)
    relayed: bool = False


def resolve_comms(
    *,
    distance: int,
    ridge_shadowed: bool,
    jam_strength: int,
    local_relay: bool,
    aew_up: bool,
    base_delay: int = 1,
) -> CommsOutcome:
    """통신 상태 결정. 입력은 전부 정수이고 결과는 순수 함수다.

    loss = 10×거리 + (능선 음영 400) + 재밍 세기 − (AEW 중계 400) − (국지 중계 250)
    LINKED < 500 ≤ DEGRADED < 850 ≤ SEVERED
    """
    loss = 10 * distance
    if ridge_shadowed:
        loss += 400
    loss += jam_strength
    relayed = False
    if aew_up and distance <= AEW_RELAY_RANGE:
        loss -= 400
        relayed = True
    if local_relay:
        loss -= 250
        relayed = True
    loss = max(0, min(2000, loss))
    if loss >= DEGRADED_MAX:
        return CommsOutcome(state="SEVERED", delay_ticks=0, loss=loss, relayed=relayed)
    if loss >= LINKED_MAX:
        return CommsOutcome(
            state="DEGRADED", delay_ticks=base_delay + 2, loss=loss, relayed=relayed
        )
    return CommsOutcome(
        state="LINKED", delay_ticks=base_delay, loss=loss, relayed=relayed
    )


def worst_comms(states: tuple[CommsState, ...]) -> CommsState:
    """여러 링크 중 가장 나쁜 상태. 대대 통신은 최악 링크가 결정한다."""
    rank = {"LINKED": 0, "DEGRADED": 1, "SEVERED": 2}
    return max(states, key=lambda s: rank[s]) if states else "LINKED"
