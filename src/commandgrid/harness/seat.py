"""좌석 정의 — 진영당 하나의 C2 좌석 (N-27, 설계 §4.1·§4.7·§4.10).

v0.3은 지휘를 **진영당 한 좌석**으로 접는다. 그 하나가 COP 전체(`formation_id=None`)를 보고 11종
명령을 내며, 제대 수와 무관하게 좌석은 1개다. 레거시 3좌석(`COMMANDER`·`BATTALION`·`SORTIE`)은
**명시적 옵트인 대조군**으로만 만든다 — 통합이 성과를 깎지 않았는지를 같은 코드로 비교하기 위해서다
(C-10·C-12, §4.7).

좌석 스펙은 **하네스가 소유**하고 엔진은 모른다. 허용 명령·상한·유효기간은 P4-0이 연
`build_snapshot(allowed_orders=, max_orders=, valid_ticks=)` 오버라이드 경로로만 세계에 닿는다(K-4).
역할별 기본값(`_role_orders`·`max_orders_for`·`DEFAULT_VALID_TICKS`)은 **레거시 전용**으로 남긴다 —
그래야 대조군이 P4-2 이전과 한 글자도 달라지지 않는다.

호출 수는 cadence와 교전 길이의 계약이다(설계 §4.9). 45분(27,000틱)·cadence 50이면 진영당 **540회**,
10분(6,000틱)이면 **120회**다. `scheduled_calls()`가 그 값을 계산하고, 테스트가 실측과 대조한다.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Literal

from ..core.agents import AgentAdapter, AsyncAgentAdapter
from ..core.ids import TICK_MS, Side
from ..core.snapshot import DEFAULT_VALID_TICKS, FogOfWarSnapshot, Role, build_snapshot
from ..core.world import WorldState
from .scheduler import AgentSlot

SeatMode = Literal["c2", "legacy"]
SEAT_MODES: tuple[SeatMode, ...] = ("c2", "legacy")
#: P4-2부터 기본은 단일 C2 좌석이다(N-27). 레거시 3좌석은 옵트인 대조군.
DEFAULT_SEAT_MODE: SeatMode = "c2"

#: C2 좌석 이름. `seat_id = "{SIDE}:TOC-C2"` (§4.1).
C2_SEAT_NAME: str = "TOC-C2"
#: C2 좌석이 내는 명령 11종(§4.1) — 역할 기본값이 아니라 **좌석 스펙**이 정한다.
C2_ORDERS: tuple[str, ...] = (
    "move",
    "attack",
    "defend",
    "support_fire",
    "resupply",
    "recon",
    "jam",
    "withdraw",
    "hold",
    "sortie",
    "naval_gunfire",
)
#: 스냅샷 모델 상한(`le=12`)과 같은 값. 넘는 명령은 다음 지휘 주기로 미룬다(§4.1).
C2_MAX_ORDERS: int = 12
#: P-표준 cadence — 5초(50틱).
C2_CADENCE_TICKS: int = 50
#: 명목 데드라인. COP 유효기간도 여기서 나온다(명목 = 실효, §4.10).
C2_DEADLINE_MS: int = 2_000
#: 유효 20틱 = 2,000 ms / 100 ms.
C2_VALID_TICKS: int = C2_DEADLINE_MS // TICK_MS
#: 레거시 좌석 cadence(SPEC §3.6). P4-2 이전 값 그대로 — 대조군이 달라지면 비교가 아니다.
LEGACY_CADENCES: dict[Role, int] = {"COMMANDER": 150, "BATTALION": 30, "SORTIE": 50}
#: 호출 수 계약의 두 지평(설계 §4.9): 45분·10분.
CALL_HORIZONS: tuple[int, ...] = (27_000, 6_000)

Agent = AgentAdapter | AsyncAgentAdapter


def scheduled_calls(ticks: int, cadence_ticks: int) -> int:
    """`ticks` 틱짜리 교전에서 이 cadence 좌석이 due인 횟수(= 모델 호출 수).

    틱 0이 첫 due다(하네스가 `tick % cadence == 0`으로 판정한다). 27,000틱·50틱 → 540.
    """
    if cadence_ticks < 1:
        raise ValueError("cadence_ticks must be >= 1")
    if ticks <= 0:
        return 0
    return (ticks + cadence_ticks - 1) // cadence_ticks


@dataclass(frozen=True)
class SeatSpec:
    """좌석 하나의 계약. `None`인 스펙 필드는 **역할 기본값**을 쓴다는 뜻이다(레거시 전용).

    C2 좌석은 모든 필드가 구체값이다 — 그래야 "무엇을 몇 개까지 언제까지"가 좌석에서 확정되고
    엔진·프롬프트·라우터가 같은 값을 본다.
    """

    side: Side
    seat_id: str
    role: Role
    cadence_ticks: int
    formation_id: str | None = None
    allowed_orders: tuple[str, ...] | None = None
    max_orders: int | None = None
    valid_ticks: int | None = None
    deadline_ticks: int | None = None
    #: 실패 시 결정론 폴백을 켤 좌석인가(§4.11). 단일 C2 좌석만 켠다 — 레거시 대조군은 현행 유지.
    fallback: bool = False
    #: 레거시 대조군 좌석인가.
    legacy: bool = False

    @property
    def is_c2(self) -> bool:
        return not self.legacy

    @property
    def deadline_ms(self) -> int | None:
        """좌석 데드라인(ms). None이면 에이전트가 보고한 지연 상한을 쓴다(레거시)."""
        return None if self.deadline_ticks is None else self.deadline_ticks * TICK_MS

    @property
    def effective_valid_ticks(self) -> int:
        return DEFAULT_VALID_TICKS[self.role] if self.valid_ticks is None else self.valid_ticks

    def with_cadence(self, cadence_ticks: int) -> SeatSpec:
        """cadence만 바꾼 사본(설정의 명시적 cadence·M-9 `cadence_shift`용)."""
        return replace(self, cadence_ticks=max(1, cadence_ticks))

    def snapshot(self, world: WorldState) -> FogOfWarSnapshot:
        """이 좌석이 보는 관측 — 좌석 스펙 오버라이드를 그대로 건다(K-4)."""
        return build_snapshot(
            world,
            self.side,
            self.role,
            formation_id=self.formation_id,
            allowed_orders=self.allowed_orders,
            max_orders=self.max_orders,
            valid_ticks=self.valid_ticks,
        )

    def due(self, tick: int) -> bool:
        return tick % self.cadence_ticks == 0

    def calls_within(self, ticks: int) -> int:
        return scheduled_calls(ticks, self.cadence_ticks)

    def to_slot(self, agent: Agent) -> AgentSlot:
        """이 좌석의 계약을 스케줄러 슬롯으로 옮긴다(에이전트는 호출자가 고른다)."""
        return AgentSlot.for_agent(
            agent,
            self.side,
            self.role,
            cadence_ticks=self.cadence_ticks,
            formation_id=self.formation_id,
            deadline_ticks=self.deadline_ticks,
            allowed_orders=self.allowed_orders,
            max_orders=self.max_orders,
            valid_ticks=self.valid_ticks,
            seat_id=self.seat_id,
            fallback=self.fallback,
        )

    def summary(self) -> dict[str, object]:
        """manifest·metrics에 싣는 좌석 한 줄. 키는 고정이고 순서는 호출자가 정한다."""
        return {
            "seat_id": self.seat_id,
            "side": self.side,
            "role": self.role,
            "legacy": self.legacy,
            "cadence_ticks": self.cadence_ticks,
            "deadline_ticks": self.deadline_ticks,
            "valid_ticks": self.valid_ticks,
            "max_orders": self.max_orders,
            "allowed_orders": None if self.allowed_orders is None else list(self.allowed_orders),
            "formation_id": self.formation_id,
            "fallback": self.fallback,
        }


def c2_seat(side: Side) -> SeatSpec:
    """진영 하나의 유일한 지휘 좌석(TOC C2)."""
    return SeatSpec(
        side=side,
        seat_id=f"{side}:{C2_SEAT_NAME}",
        role="COMMANDER",  # 프로토콜 역할은 호환 유지(§4.1) — 의미는 "TOC 지휘통제관"
        cadence_ticks=C2_CADENCE_TICKS,
        formation_id=None,  # COP는 전구다. 제대는 구획일 뿐 명령 스코프가 아니다
        allowed_orders=C2_ORDERS,
        max_orders=C2_MAX_ORDERS,
        valid_ticks=C2_VALID_TICKS,
        deadline_ticks=C2_VALID_TICKS,
        fallback=True,
        legacy=False,
    )


def legacy_seats(side: Side, *, formation_id: str | None = None) -> tuple[SeatSpec, ...]:
    """P4-2 이전의 3좌석 대조군. 스펙 필드는 `None` — 역할 기본값이 그대로 걸린다."""
    return (
        SeatSpec(
            side=side,
            seat_id=f"{side}:COMMANDER",
            role="COMMANDER",
            cadence_ticks=LEGACY_CADENCES["COMMANDER"],
            legacy=True,
        ),
        SeatSpec(
            side=side,
            seat_id=f"{side}:BATTALION",
            role="BATTALION",
            cadence_ticks=LEGACY_CADENCES["BATTALION"],
            formation_id=formation_id,
            legacy=True,
        ),
        SeatSpec(
            side=side,
            seat_id=f"{side}:SORTIE",
            role="SORTIE",
            cadence_ticks=LEGACY_CADENCES["SORTIE"],
            legacy=True,
        ),
    )


def seats_for(
    side: Side, mode: SeatMode = DEFAULT_SEAT_MODE, *, formation_id: str | None = None
) -> tuple[SeatSpec, ...]:
    """모드별 좌석 목록. `c2` = 1좌석(기본), `legacy` = 3좌석(옵트인 대조군)."""
    if mode == "c2":
        return (c2_seat(side),)
    if mode == "legacy":
        return legacy_seats(side, formation_id=formation_id)
    raise ValueError(f"unknown seat mode: {mode!r} (use {', '.join(SEAT_MODES)})")


def plan_seats(
    mode: SeatMode = DEFAULT_SEAT_MODE,
    *,
    sides: tuple[Side, ...] = ("BLUE", "RED"),
    formation_of: dict[Side, str | None] | None = None,
) -> dict[Side, tuple[SeatSpec, ...]]:
    """진영 전체의 좌석 계획. `formation_of`는 레거시 BATTALION 스코프용이다."""
    lookup = formation_of or {}
    return {side: seats_for(side, mode, formation_id=lookup.get(side)) for side in sides}
