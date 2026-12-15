from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, SkipValidation, TypeAdapter, model_validator

from .air import AirPool, SortieRole
from .bake import BakedOntology, BakeViolation, bake
from .ids import FormationId, IntentId, OrderId, Sector, Side, Tick, UnitId
from .ontology import Capability, OntologyCatalog
from .terrain import TerrainMap
from .units import (
    Formation,
    HumanLock,
    Unit,
    naval_in_range,
    sector_visible,
)

Issuer = Literal["COMMANDER", "BATTALION", "HUMAN", "BOT", "SYSTEM"]
OrderKind = Literal[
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
]
VerdictStatus = Literal["ACCEPT", "REJECT"]
RejectReason = Literal[
    "WRONG_SIDE",
    "UNKNOWN_UNIT",
    "UNKNOWN_FORMATION",
    "SCOPE_VIOLATION",
    "HUMAN_LOCK",
    "COMMS_SEVERED",
    "PHASE_NOT_ALLOWED",
    "NO_NAVAL_ROUNDS",
    "NO_AIRFRAME",
    "OUT_OF_BOUNDS",
    "EXPIRED",
    "DUPLICATE",
    "NOT_COMBAT_EFFECTIVE",
    "OUT_OF_RANGE",
    "NO_OBSERVER",
    "WRONG_PLATFORM",
]


class OrderBase(BaseModel):
    """모든 명령의 공통 봉투. 엔진은 이 봉투만 보고 수락·전달을 판정한다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    order_id: OrderId
    side: Side
    issuer: Issuer
    formation_id: FormationId | None = None  # BATTALION 발행 시 필수
    issued_at_tick: Tick
    expires_at_tick: Tick
    priority: int = Field(default=1, ge=0, le=3)  # 0 = 인간 직권, 3 = 후순위
    intent_ref: IntentId | None = None
    rationale: str = Field(default="", max_length=280)  # 감사·Evals용, 적 스냅샷에는 안 들어감

    @model_validator(mode="after")
    def _check_envelope(self) -> OrderBase:
        if self.expires_at_tick <= self.issued_at_tick:
            raise ValueError("expires_at_tick must be after issued_at_tick")
        if self.issuer == "BATTALION" and self.formation_id is None:
            raise ValueError("BATTALION issuer requires formation_id")
        return self


class MoveOrder(OrderBase):
    kind: Literal["move"] = "move"
    unit_id: UnitId
    to: Sector
    mode: Literal["FOOT", "TRACK", "ROAD"] = "TRACK"
    dispersion: Literal["COLUMN", "SPREAD"] = "SPREAD"


class AttackOrder(OrderBase):
    kind: Literal["attack"] = "attack"
    unit_id: UnitId
    target: Sector
    target_unit_id: UnitId | None = None
    fire: Literal["DIRECT", "SUPPRESS", "ASSAULT"] = "DIRECT"


class DefendOrder(OrderBase):
    kind: Literal["defend"] = "defend"
    unit_id: UnitId
    sector: Sector
    posture: Literal["HASTY", "DELIBERATE"] = "HASTY"
    fallback: Sector | None = None


class SupportFireOrder(OrderBase):
    kind: Literal["support_fire"] = "support_fire"
    battery_id: UnitId
    target: Sector
    rounds: int = Field(default=6, ge=1, le=40)
    duration_ticks: int = Field(default=100, ge=1, le=600)
    observed_by: UnitId | None = None


class ResupplyOrder(OrderBase):
    kind: Literal["resupply"] = "resupply"
    supplier_id: UnitId
    receiver_id: UnitId
    urgency: Literal["ROUTINE", "PRIORITY", "EMERGENCY"] = "PRIORITY"


class ReconOrder(OrderBase):
    kind: Literal["recon"] = "recon"
    unit_id: UnitId
    area: Sector
    radius: int = Field(default=2, ge=1, le=5)


class JamOrder(OrderBase):
    kind: Literal["jam"] = "jam"
    unit_id: UnitId
    target: Sector
    band: Literal["VHF", "UHF", "SAT"] = "VHF"
    duration_ticks: int = Field(default=300, ge=1, le=1200)


class WithdrawOrder(OrderBase):
    kind: Literal["withdraw"] = "withdraw"
    unit_id: UnitId
    to: Sector


class HoldOrder(OrderBase):
    kind: Literal["hold"] = "hold"
    unit_id: UnitId


class SortieOrder(OrderBase):
    kind: Literal["sortie"] = "sortie"
    role: SortieRole
    sector: Sector
    mission: Literal["STATION", "RECON", "INTERCEPT", "CAS", "SEAD"] = "STATION"
    duration_ticks: int = Field(default=300, ge=1, le=1200)


class NavalGunfireOrder(OrderBase):
    kind: Literal["naval_gunfire"] = "naval_gunfire"
    target: Sector
    rounds: int = Field(default=2, ge=1, le=3)
    spotter_id: UnitId | None = None


Order = Annotated[
    MoveOrder
    | AttackOrder
    | DefendOrder
    | SupportFireOrder
    | ResupplyOrder
    | ReconOrder
    | JamOrder
    | WithdrawOrder
    | HoldOrder
    | SortieOrder
    | NavalGunfireOrder,
    Field(discriminator="kind"),
]
ORDER_ADAPTER: TypeAdapter[Order] = TypeAdapter(Order)


class OrderVerdict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: VerdictStatus
    reason: RejectReason | Literal["OK"] = "OK"
    detail: str = Field(default="", max_length=200)
    retryable: bool = False
    deliver_ticks: int = Field(default=0, ge=0, le=20)

    @property
    def accepted(self) -> bool:
        return self.status == "ACCEPT"


class OrderContext(BaseModel):
    """검증에 필요한 세계의 최소 투영. 엔진은 이 컨텍스트만 넘긴다.

    판정은 **bake 테이블만** 읽는다(I-11). `ontology`는 경계(테스트·스크립트)가 카탈로그만
    넘겼을 때의 호환용이고, 한 번 bake해서 `baked`로 바꿔 둔다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    side: Side
    phase: Literal["H_HOUR", "INLAND", "ENDED"]
    tick: Tick
    units: tuple[Unit, ...]
    formations: tuple[Formation, ...]
    human_locks: tuple[HumanLock, ...] = ()
    naval_rounds: dict[Side, int] = Field(default_factory=dict)
    air_pool: AirPool | None = None
    #: 관측 판정(능선 음영)에 쓰는 지형. 없으면 거리만 본다(최소 컨텍스트).
    terrain: TerrainMap | None = None
    #: 카탈로그 원문. 핫패스는 읽지 않는다 — `baked`가 없을 때 한 번 컴파일하는 용도다.
    ontology: SkipValidation[OntologyCatalog | None] = Field(default=None, exclude=True, repr=False)
    #: 컴파일된 정수 테이블. 엔진은 이것만 본다(직렬화·해시 대상 아님, I-11).
    baked: SkipValidation[BakedOntology | None] = Field(default=None, exclude=True, repr=False)

    @model_validator(mode="after")
    def _bind_baked(self) -> OrderContext:
        """카탈로그만 넘어왔으면 여기서 한 번 컴파일한다(엔진은 `baked=`로 바로 넘긴다)."""
        if self.baked is None:
            if self.ontology is None:
                raise ValueError("OrderContext needs baked tables or an ontology catalog")
            object.__setattr__(self, "baked", bake(self.ontology))
        return self

    def unit(self, unit_id: str) -> Unit | None:
        for unit in self.units:
            if unit.unit_id == unit_id:
                return unit
        return None

    def formation(self, formation_id: str) -> Formation | None:
        for f in self.formations:
            if f.formation_id == formation_id:
                return f
        return None


TARGET_UNIT_FIELDS = (
    "unit_id",
    "battery_id",
    "supplier_id",
    "receiver_id",
    "spotter_id",
)


def target_unit_id(order: Order) -> UnitId | None:
    """명령이 지시하는 1차 부대. 통신·잠금 판정의 기준."""
    for name in TARGET_UNIT_FIELDS:
        value = getattr(order, name, None)
        if value is not None and name != "spotter_id":
            return str(value)
    return None


def capability_range(
    baked: BakedOntology, unit: Unit, capability: Capability, band: str | None
) -> int:
    """그 부대가 그 능력으로 닿는 거리(sector). bake 테이블 + 지형 보정(§4.4).

    판정(`validate_order`)과 집행(`tick.py`)이 같은 테이블을 쓰도록 한 곳에 둔다. 능력이 없으면 0.
    """
    return baked.reach(unit.kind, capability, band)


def baked_of(ctx: OrderContext) -> BakedOntology:
    """컨텍스트의 bake 테이블(비-옵셔널 접근). 계약 위반은 조용히 넘기지 않는다."""
    baked = ctx.baked
    if baked is None:  # 검증기가 채우므로 도달하지 않는다
        raise BakeViolation("order context has no baked ontology")
    return baked


def validate_order(ctx: OrderContext, order: Order) -> OrderVerdict:
    """명령 수락 판정. 부작용 없음 — 세계를 바꾸지 않고, 카탈로그도 조회하지 않는다."""
    baked = baked_of(ctx)
    if order.side != ctx.side:
        return OrderVerdict(status="REJECT", reason="WRONG_SIDE", detail=f"order side {order.side}")
    if order.expires_at_tick <= ctx.tick:
        return OrderVerdict(status="REJECT", reason="EXPIRED", detail="past expiry")
    if ctx.phase == "ENDED":
        return OrderVerdict(status="REJECT", reason="PHASE_NOT_ALLOWED", detail="match ended")

    if isinstance(order, SortieOrder):
        if ctx.air_pool is None or ctx.air_pool.available(order.role) <= 0:
            return OrderVerdict(status="REJECT", reason="NO_AIRFRAME", detail=order.role)
        return OrderVerdict(status="ACCEPT", deliver_ticks=1)

    if isinstance(order, NavalGunfireOrder):
        if ctx.phase != "H_HOUR":
            return OrderVerdict(status="REJECT", reason="PHASE_NOT_ALLOWED", detail="inland phase")
        if ctx.naval_rounds.get(ctx.side, 0) < order.rounds:
            return OrderVerdict(
                status="REJECT",
                reason="NO_NAVAL_ROUNDS",
                detail=f"left={ctx.naval_rounds.get(ctx.side, 0)}",
            )
        if not naval_in_range(order.target, baked):
            return OrderVerdict(
                status="REJECT",
                reason="OUT_OF_RANGE",
                detail=f"x={order.target.x} outside naval range",
            )
        if order.spotter_id is not None:
            spotter = ctx.unit(str(order.spotter_id))
            if spotter is None or spotter.side != ctx.side:
                return OrderVerdict(
                    status="REJECT", reason="UNKNOWN_UNIT", detail=str(order.spotter_id)
                )
            if not spotter.alive:
                return OrderVerdict(
                    status="REJECT", reason="NOT_COMBAT_EFFECTIVE", detail="spotter destroyed"
                )
            if spotter.comms == "SEVERED":
                return OrderVerdict(
                    status="REJECT",
                    reason="COMMS_SEVERED",
                    detail="spotter link down",
                    retryable=True,
                )
            if not baked.has(spotter.kind, "SPOTTER"):
                return OrderVerdict(
                    status="REJECT",
                    reason="NO_OBSERVER",
                    detail=f"spotter kind {spotter.kind} has no SPOTTER capability",
                    retryable=True,
                )
            if not sector_visible(spotter, order.target, baked, ctx.terrain):
                return OrderVerdict(
                    status="REJECT",
                    reason="NO_OBSERVER",
                    detail=f"spotter {spotter.unit_id} cannot see target",
                    retryable=True,
                )
        return OrderVerdict(status="ACCEPT", deliver_ticks=2)

    unit_id = target_unit_id(order)
    if unit_id is None:
        return OrderVerdict(status="REJECT", reason="UNKNOWN_UNIT", detail="order names no unit")
    unit = ctx.unit(unit_id)
    if unit is None or unit.side != ctx.side:
        return OrderVerdict(status="REJECT", reason="UNKNOWN_UNIT", detail=unit_id)
    if not unit.alive:
        return OrderVerdict(status="REJECT", reason="NOT_COMBAT_EFFECTIVE", detail="destroyed")
    if order.issuer == "BATTALION":
        formation = ctx.formation(str(order.formation_id))
        if formation is None or formation.side != ctx.side:
            return OrderVerdict(
                status="REJECT",
                reason="UNKNOWN_FORMATION",
                detail=str(order.formation_id),
            )
        if unit.unit_id not in formation.unit_ids:
            return OrderVerdict(
                status="REJECT",
                reason="SCOPE_VIOLATION",
                detail="unit not in issuing formation",
            )
    if order.issuer != "HUMAN":
        for lock in ctx.human_locks:
            if lock.unit_id == unit.unit_id and lock.active(ctx.tick):
                return OrderVerdict(
                    status="REJECT",
                    reason="HUMAN_LOCK",
                    detail=f"human until {lock.until_tick}",
                    retryable=True,
                )
    if isinstance(order, SupportFireOrder):
        band = None if ctx.terrain is None else ctx.terrain.cell(unit.sector).band
        reach = capability_range(baked, unit, "INDIRECT_FIRE", band)
        if reach == 0:
            return OrderVerdict(status="REJECT", reason="WRONG_PLATFORM", detail=unit.kind)
        if unit.sector.chebyshev(order.target) > reach:
            return OrderVerdict(
                status="REJECT",
                reason="OUT_OF_RANGE",
                detail=f"{unit.sector.chebyshev(order.target)} > {reach}",
            )
        if unit.ammo < 50:
            return OrderVerdict(status="REJECT", reason="NOT_COMBAT_EFFECTIVE", detail="ammo")
    if isinstance(order, JamOrder):
        band = None if ctx.terrain is None else ctx.terrain.cell(unit.sector).band
        reach = capability_range(baked, unit, "JAMMING", band)
        if reach == 0:
            return OrderVerdict(status="REJECT", reason="WRONG_PLATFORM", detail=unit.kind)
        jam_distance = unit.sector.chebyshev(order.target)
        if jam_distance > reach:
            return OrderVerdict(
                status="REJECT",
                reason="OUT_OF_RANGE",
                detail=f"{jam_distance} > {reach}",
            )
    if unit.comms == "SEVERED":
        return OrderVerdict(
            status="REJECT", reason="COMMS_SEVERED", detail="link down", retryable=True
        )
    delay = 1 if unit.comms == "LINKED" else 3
    return OrderVerdict(status="ACCEPT", deliver_ticks=delay)


def parse_order(payload: object) -> Order:
    """JSON → Order. 어댑터 응답 검증의 단일 진입점."""
    return ORDER_ADAPTER.validate_python(payload)


def max_orders_for(snapshot_role: str) -> int:
    """관측 역할별 1회 응답 명령 상한. 지휘관은 적게, 부대장은 조금 더."""
    return {"COMMANDER": 3, "BATTALION": 8, "SORTIE": 2}.get(snapshot_role, 4)
