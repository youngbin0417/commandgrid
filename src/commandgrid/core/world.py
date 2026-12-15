from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .air import AirPool, AirspaceCell, Sortie
from .balance import BalanceProfile
from .comms import Jammer
from .ids import PROTOCOL_VERSION, ObjectiveId, Sector, Side, Tick, UnitId
from .intent import CommanderIntent
from .ontology import OntologyCatalog, UnitKind
from .supply import SupplyRoute
from .terrain import TerrainMap
from .units import Formation, HumanLock, Unit

Phase = Literal["H_HOUR", "INLAND", "ENDED"]


class Objective(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    objective_id: ObjectiveId
    name: str = Field(max_length=40)
    sector: Sector
    weight: int = Field(default=3, ge=1, le=5)
    holder: Side | None = None
    held_ticks: Tick = 0
    required_hold_ticks: int = Field(default=600, ge=0, le=6000)
    #: 이 목표를 `required_hold_ticks` 동안 연속 점유하면 승리하는가(§2.8).
    hold_victory: bool = False
    #: 한 번이라도 교전으로 점유가 흔들렸는가. 시작부터 방어군이 쥐고 있던 목표의
    #: 즉시 승리를 막는다 — "점령 후 유지"만 승리다.
    ever_contested: bool = False


class ContactRecord(BaseModel):
    """관측 측이 기억하는 적 접촉. 스냅샷은 이 기록만 읽는다 (원본 좌표 누출 금지)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    observer_side: Side
    enemy_unit_id: UnitId
    kind: UnitKind
    sector: Sector
    last_seen_tick: Tick
    confidence: int = Field(default=900, ge=0, le=1000)


class Event(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    event_id: str = Field(pattern=r"^evt-\d{6}-\d{4}$")
    tick: Tick
    kind: Literal[
        "CONTACT",
        "ENGAGEMENT",
        "LOSS",
        "COMMS_SEVERED",
        "COMMS_RESTORED",
        "MSR_INTERDICTED",
        "MSR_RESTORED",
        "AIR_CONTACT",
        "SORTIE_LOST",
        "OBJECTIVE_CHANGED",
        "HUMAN_OVERRIDE",
        "PHASE_CHANGED",
    ]
    side: Side | None = None
    sector: Sector | None = None
    summary: str = Field(default="", max_length=120)
    magnitude: int = 0


def _initial_naval_rounds() -> dict[Side, int]:
    return {"BLUE": 0, "RED": 0}


class WorldState(BaseModel):
    """엔진의 전체 상태. 이 객체 하나가 리플레이의 기준이다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    protocol_version: Literal[1] = 1
    match_id: str = Field(pattern=r"^m-[a-z0-9-]{3,32}$")
    scenario_id: str = Field(pattern=r"^sc-[a-z0-9-]{3,32}$")
    seed: int = Field(ge=0)
    tick: Tick = 0
    phase: Phase = "H_HOUR"
    time_limit_ticks: int = Field(default=27_000, ge=1)
    beachhead_ticks: int = Field(default=6_000, ge=0)

    terrain: TerrainMap
    units: tuple[Unit, ...]
    formations: tuple[Formation, ...]
    supply: tuple[SupplyRoute, ...]
    jammers: tuple[Jammer, ...] = ()
    sorties: tuple[Sortie, ...] = ()
    air_pools: tuple[AirPool, ...] = ()
    airspace: tuple[AirspaceCell, ...] = ()
    objectives: tuple[Objective, ...]
    intents: tuple[CommanderIntent, ...] = ()
    human_locks: tuple[HumanLock, ...] = ()
    contact_memory: tuple[ContactRecord, ...] = ()
    naval_rounds: dict[Side, int] = Field(default_factory=_initial_naval_rounds)
    balance: BalanceProfile = Field(default_factory=BalanceProfile)
    #: 병종·무기·능력·상성·제약 카탈로그. 시나리오가 주입하고, 엔진은 여기서만 수치를 읽는다.
    #: 상태에 들어가므로 카탈로그가 바뀌면 `state_hash()`가 바뀐다(의도된 변경은 기준선 갱신).
    ontology: OntologyCatalog
    events: tuple[Event, ...] = ()
    winner: Side | None = None

    @property
    def unit_index(self) -> dict[str, Unit]:
        return {u.unit_id: u for u in self.units}

    @property
    def catalog_hash(self) -> str:
        """온톨로지 지문. 리플레이·아티팩트가 이 값을 함께 남긴다."""
        return self.ontology.catalog_hash()

    def unit(self, unit_id: str) -> Unit:
        for u in self.units:
            if u.unit_id == unit_id:
                return u
        raise KeyError(unit_id)

    def formation(self, formation_id: str) -> Formation:
        for f in self.formations:
            if f.formation_id == formation_id:
                return f
        raise KeyError(formation_id)

    def units_of(self, side: Side) -> tuple[Unit, ...]:
        return tuple(u for u in self.units if u.side == side)

    def formation_of(self, unit: Unit) -> Formation:
        return self.formation(unit.formation_id)

    def intent_of(self, side: Side) -> CommanderIntent | None:
        candidates = [i for i in self.intents if i.side == side]
        return max(candidates, key=lambda i: i.issued_at_tick) if candidates else None

    def route_of(self, side: Side) -> SupplyRoute | None:
        for route in self.supply:
            if route.side == side:
                return route
        return None

    def air_pool(self, side: Side) -> AirPool | None:
        for pool in self.air_pools:
            if pool.side == side:
                return pool
        return None

    def score(self, side: Side) -> int:
        return sum(o.weight * o.held_ticks for o in self.objectives if o.holder == side)

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    def state_hash(self) -> str:
        return hashlib.blake2b(self.canonical_json().encode(), digest_size=12).hexdigest()

    def static_context_id(self) -> str:
        """프롬프트 캐싱용 정적 컨텍스트 해시: 시나리오·지형·규칙 버전·온톨로지 카탈로그.

        카탈로그가 바뀌면 정적 prefix(온톨로지 요약 포함)도 바뀌므로 키에 넣는다 — 카탈로그가
        달라진 두 매치가 같은 캐시 항목을 공유하면 안 된다.
        """
        blob = (
            f"{PROTOCOL_VERSION}|{self.scenario_id}|{self.terrain.static_hash()}"
            f"|{self.catalog_hash}"
        )
        return hashlib.blake2b(blob.encode(), digest_size=8).hexdigest()
