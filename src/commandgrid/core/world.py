from __future__ import annotations

import hashlib
import json
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from .air import AirPool, AirspaceCell, Sortie
from .bake import BakedOntology, bake
from .balance import BalanceProfile
from .comms import Jammer
from .ids import PROTOCOL_VERSION, ObjectiveId, Sector, Side, Tick, UnitId
from .intent import CommanderIntent
from .ontology import OntologyCatalog, UnitKind
from .supply import SupplyRoute
from .terrain import TerrainMap
from .units import Formation, HumanLock, Unit

Phase = Literal["H_HOUR", "INLAND", "ENDED"]

#: 해시 계약 버전 — 2는 "상태 해시가 온톨로지 지문을 포함한다"는 선언이다(H-1, I-12).
HASH_CONTRACT_VERSION: Final[int] = 2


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
    #: 병종·무기·능력·상성·제약 카탈로그. 시나리오가 주입한다. 상태에 들어가지만 **해시에는
    #: 본문이 아니라 지문(`ontology_hash`)만** 들어간다 — 매 해시마다 8 KB를 다시 직렬화하지
    #: 않기 위해서다(계약 v2, §6.1). 경계(프롬프트·웹·시나리오)만 이 원문을 읽는다.
    ontology: OntologyCatalog
    events: tuple[Event, ...] = ()
    winner: Side | None = None

    #: 카탈로그를 컴파일한 정수 테이블. **상태가 아니라 캐시**이므로 직렬화·해시 대상이 아니다.
    #: `baked` 프로퍼티로 읽고, 핫패스(`step`·판정·관측)는 오직 이것만 본다(I-11).
    _baked: BakedOntology | None = PrivateAttr(default=None)
    #: 어느 카탈로그 객체로 컴파일했는지(동일성). `model_copy`로 카탈로그를 갈아끼우면
    #: 지문을 다시 계산하지 않고도 다른 객체임을 알 수 있다 — 갱신된 카탈로그는 새로 컴파일한다.
    _baked_key: int | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def _bind_ontology(self) -> WorldState:
        """카탈로그에 bake 테이블을 한 번 묶는다. 팩토리·테스트를 고치지 않아도 되게 여기서 한다.

        `model_copy`(틱 진행)는 검증을 다시 돌지 않으므로 테이블이 매 틱 재사용된다.
        """
        self._baked = bake(self.ontology)
        self._baked_key = id(self.ontology)
        return self

    @property
    def baked(self) -> BakedOntology:
        """컴파일된 정수 테이블. 조회는 O(1) — 동일성 한 번 비교 뒤에는 필드 읽기뿐이다."""
        baked = self._baked
        if baked is None or self._baked_key != id(self.ontology):
            baked = bake(self.ontology)
            self._baked = baked
            self._baked_key = id(self.ontology)
        return baked

    @property
    def ontology_hash(self) -> str:
        """카탈로그 지문(32자). 해시·매니페스트·리플레이 검증의 1순위 입력(H-1)."""
        return self.baked.ontology_hash

    @property
    def bake_hash(self) -> str:
        """bake 테이블 지문(16자). bake 코드가 바뀌면 카탈로그가 같아도 달라진다(H-2)."""
        return self.baked.bake_hash

    @property
    def ontology_bake_version(self) -> int:
        return self.baked.bake_version

    @property
    def unit_index(self) -> dict[str, Unit]:
        return {u.unit_id: u for u in self.units}

    @property
    def catalog_hash(self) -> str:
        """`ontology_hash`의 deprecated 별칭 — 같은 값이다(기존 도구 호환, H-2)."""
        return self.ontology_hash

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

    def hash_payload(self) -> dict[str, Any]:
        """해시 입력(계약 v2) — 상태 본문 + 온톨로지 지문 + 계약 버전."""
        payload = self.model_dump(mode="json", exclude={"ontology"})
        payload["ontology_hash"] = self.ontology_hash
        payload["bake_hash"] = self.bake_hash
        payload["hash_contract_version"] = HASH_CONTRACT_VERSION
        return payload

    def canonical_json(self) -> str:
        """해시 입력의 정규 직렬화. 같은 상태·같은 카탈로그면 같은 바이트다."""
        return json.dumps(self.hash_payload(), sort_keys=True, separators=(",", ":"))

    def state_hash(self) -> str:
        return hashlib.blake2b(self.canonical_json().encode(), digest_size=12).hexdigest()

    def static_context_id(self) -> str:
        """프롬프트 캐싱용 정적 컨텍스트 해시: 시나리오·지형·규칙 버전·온톨로지 지문.

        카탈로그가 바뀌면 정적 prefix(온톨로지 요약 포함)도 바뀌므로 키에 넣는다 — 카탈로그가
        달라진 두 매치가 같은 캐시 항목을 공유하면 안 된다.
        """
        blob = (
            f"{PROTOCOL_VERSION}|{self.scenario_id}|{self.terrain.static_hash()}"
            f"|{self.ontology_hash}"
        )
        return hashlib.blake2b(blob.encode(), digest_size=8).hexdigest()
