"""COA(Course of Action) — 지휘 결정 하나의 봉투와 근거 참조 무결성 (설계 §4.3, N-28, P4-6).

에이전트의 응답은 명령 배열이 아니라 **코스 오브 액션 하나**다. 명령은 그 안의 `actions`이고,
판단의 근거·리스크·기대 효과가 같은 봉투에 들어간다(설계 §4.3). 이 모듈은 그 봉투를 **순수
함수**로 읽고 검증한다 — 클록·난수·네트워크·환경변수를 읽지 않는다.

무엇을 지키는가

- **근거는 참조다**(N-28, I-14). `rationale[].ref`는 COP·baked에 **실재하는 식별자**여야 한다:
  아군 부대 id, 접촉 추적 번호, 목표 id, 보급로 id, 온톨로지 능력·병종·지형대, 틱. 없는 참조는
  **그 근거만** 버리고 세어 남긴다(`dropped_rationale`). 명령은 살린다 — 근거 하나가 틀렸다고
  지휘를 멈추지 않되, 근거가 0개가 되면 `rationale_coverage=0`으로 정직하게 기록한다.
- **승인은 내릴 수 없다**. 에이전트는 `approval.required`를 올릴 수만 있다. 고영향 트리거
  (ROE 제한 구역 화력·소티·재밍·제대 철수·예비대 투입)는 하네스가 `triggers()`로 **강제**한다
  (N-29, 설계 §4.4). 자기 신고에 맡기면 "승인을 피하려고 안 붙이는" 경로가 생긴다.
- **명령 상한과 중복은 여기서 정리한다**(§4.3 검증 5·6). `max_orders`를 넘으면 우선순위가 낮은
  항(큰 `priority`)부터 자르고, 같은 부대에 여러 명령이 오면 마지막 것만 남긴다. 엔진의
  `DUPLICATE` 판정과 겹치지 않게 사전에 정리한다.
- **배열 응답도 받는다**(§4.12 전환기 호환). 명령 배열만 온 응답은 `from_orders`가 `coa_id`를
  자동 부여하고 `rationale=[]`·`approval.required=false`로 남긴다. **없는 근거를 지어내지 않는다** —
  `rationale_coverage=0`이 그 사실이다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal

from ...core.bake import BakedOntology
from ...core.ids import Sector, Side
from ...core.orders import Order, parse_order, target_unit_id
from ...core.snapshot import FogOfWarSnapshot

#: 리스크 수준(§4.3).
CoaRisk = Literal["low", "moderate", "high"]
#: 근거 참조의 종류(§4.3) — `ref`를 무엇으로 해석할지 정한다.
RationaleKind = Literal["unit", "contact", "obj", "msr", "onto", "cap", "band", "tick"]
#: 승인 트리거 6종(§4.4).
TriggerKind = Literal[
    "fires_in_restricted_zone",
    "sortie_commit",
    "ew_jamming",
    "formation_withdraw",
    "reserve_commit",
    "objective_priority_change",
]
#: 봉투가 어디서 왔는가 — 모델이 낸 봉투(`envelope`)인지, 명령 배열을 접은 것(`orders`)인지.
CoaSource = Literal["envelope", "orders"]
#: 우선순위 참조 문법 `<kind>:<id>`의 종류(§4.3).
PriorityKind = Literal["obj", "msr", "unit", "preserve"]

RISK_LEVELS: Final[tuple[CoaRisk, ...]] = ("low", "moderate", "high")
RATIONALE_KINDS: Final[tuple[RationaleKind, ...]] = (
    "unit",
    "contact",
    "obj",
    "msr",
    "onto",
    "cap",
    "band",
    "tick",
)
TRIGGER_KINDS: Final[tuple[TriggerKind, ...]] = (
    "fires_in_restricted_zone",
    "sortie_commit",
    "ew_jamming",
    "formation_withdraw",
    "reserve_commit",
    "objective_priority_change",
)
#: 사전 승인이 필요한 고영향 트리거. `objective_priority_change`는 **통보**(사후 검토)다(§4.4).
PRE_APPROVAL_TRIGGERS: Final[tuple[TriggerKind, ...]] = (
    "fires_in_restricted_zone",
    "sortie_commit",
    "ew_jamming",
    "formation_withdraw",
    "reserve_commit",
)
#: `fires_in_restricted_zone`이 보는 명령 종류 — 표적 섹터를 갖는 화력.
FIRE_KINDS: Final[frozenset[str]] = frozenset({"support_fire", "naval_gunfire", "attack"})
PRIORITY_KINDS: Final[tuple[PriorityKind, ...]] = ("obj", "msr", "unit", "preserve")
#: 길이·개수 상한(§4.3). 넘는 값은 자르지 않고 **버린다** — 잘린 문장은 판단이 아니다.
INTENT_MAX_CHARS: Final[int] = 160
CLAIM_MAX_CHARS: Final[int] = 160
NOTE_MAX_CHARS: Final[int] = 160
MAX_PRIORITIES: Final[int] = 3
MAX_RATIONALE: Final[int] = 5
MAX_RISK_DRIVERS: Final[int] = 3
#: 같은 부대 일괄 철수로 보는 최소 철수 항 수(§4.4 `formation_withdraw`).
WITHDRAW_BATCH_MIN: Final[int] = 2
#: 모델이 비워 둔 봉투를 채울 때 쓰는 명령 수명(틱). 좌석 유효기간과 같은 값이다.
ORDER_LIFETIME_TICKS: Final[int] = 20
#: 역할 → 발행자. 좌석은 사령관 하나이고 레거시 역할도 그대로 받는다.
ISSUER_BY_ROLE: Final[Mapping[str, str]] = {
    "COMMANDER": "COMMANDER",
    "BATTALION": "BATTALION",
    "SORTIE": "COMMANDER",
}
#: 명령이 가리키는 표적 섹터 필드. `hold`·`resupply`는 표적이 없다.
TARGET_SECTOR_FIELDS: Final[Mapping[str, str]] = {
    "move": "to",
    "attack": "target",
    "defend": "sector",
    "support_fire": "target",
    "recon": "area",
    "jam": "target",
    "withdraw": "to",
    "sortie": "sector",
    "naval_gunfire": "target",
}
#: 봉투에서 명령 스키마가 아닌 키 — `actions[]` 한 항을 파싱할 때 걷어낸다.
ACTION_EXTRA_KEYS: Final[frozenset[str]] = frozenset({"ref"})


def _clamp_text(value: object, limit: int) -> str:
    """문자열 상한. 문자열이 아니면 빈 값이다(타입 오류는 호출자가 problem으로 남긴다)."""
    if not isinstance(value, str):
        return ""
    return value.strip()[:limit]


def _sector(value: object) -> tuple[int, int] | None:
    """`{x, y}`·`[x, y]` 어느 쪽이든 (x, y)로 읽는다. 없거나 틀리면 `None`."""
    if isinstance(value, Mapping):
        x, y = value.get("x"), value.get("y")
    elif isinstance(value, list | tuple) and len(value) == 2:
        x, y = value[0], value[1]
    else:
        return None
    if isinstance(x, int) and isinstance(y, int) and not isinstance(x, bool):
        return x, y
    return None


def _priority_refs(value: object) -> tuple[str, ...]:
    """`intent.priorities[]` — `<kind>:<id>` 문법만 남긴다(최대 3개)."""
    if not isinstance(value, list | tuple):
        return ()
    kept: list[str] = []
    for item in value:
        if not isinstance(item, str):
            continue
        kind, _, ref = item.partition(":")
        if not ref or kind not in PRIORITY_KINDS:
            continue
        kept.append(f"{kind}:{ref}")
    return tuple(kept[:MAX_PRIORITIES])


@dataclass(frozen=True)
class Intent:
    """의도 — 판단의 요약이며 명령이 아니다(§4.3)."""

    statement: str = ""
    revision: int = 0
    priorities: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rationale:
    """근거 하나. `ref`는 COP·baked에 실재하는 식별자다(N-28)."""

    id: str
    kind: RationaleKind
    ref: str
    claim: str = ""


@dataclass(frozen=True)
class Risk:
    """리스크 — 수준·동인(같은 참조 문법)·한 줄 메모(§4.3)."""

    level: CoaRisk = "low"
    drivers: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True)
class CoaAction:
    """작전 항목 하나 — 기존 명령 스키마 + 근거 `ref` + 판정에 쓰는 파생값."""

    order: Order
    ref: str | None = None
    target: tuple[int, int] | None = None
    unit_id: str | None = None
    formation_id: str | None = None

    @property
    def kind(self) -> str:
        return str(self.order.kind)

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "ref": self.ref,
            "order_id": self.order.order_id,
            "unit_id": self.unit_id,
            "target": None if self.target is None else [self.target[0], self.target[1]],
            "order": self.order.model_dump(mode="json"),
        }


@dataclass(frozen=True)
class Coa:
    """지휘 결정 하나의 봉투(설계 §4.3). `coa_id`가 라우팅·신용·감사 행의 조인 키다."""

    coa_id: str
    side: Side
    seat_id: str
    tick: int
    intent: Intent = Intent()
    actions: tuple[CoaAction, ...] = ()
    rationale: tuple[Rationale, ...] = ()
    risk: Risk = Risk()
    expected_moe: Mapping[str, int] = field(default_factory=dict)
    confidence_milli: int = 0
    #: 에이전트가 **신고한** 승인 요구(내릴 수는 없다 — 강제는 `validate`가 한다).
    approval_required: bool = False
    approval_reasons: tuple[str, ...] = ()
    source: CoaSource = "orders"

    @property
    def kinds(self) -> tuple[str, ...]:
        return tuple(action.kind for action in self.actions)

    def as_dict(self) -> dict[str, Any]:
        """`coa.{SIDE}.jsonl` 한 행 — 봉투 전문(설계 §12.1)."""
        return {
            "coa_id": self.coa_id,
            "side": self.side,
            "seat_id": self.seat_id,
            "tick": self.tick,
            "source": self.source,
            "intent": {
                "statement": self.intent.statement,
                "revision": self.intent.revision,
                "priorities": list(self.intent.priorities),
            },
            "actions": [action.as_dict() for action in self.actions],
            "rationale": [
                {"id": item.id, "kind": item.kind, "ref": item.ref, "claim": item.claim}
                for item in self.rationale
            ],
            "risk": {
                "level": self.risk.level,
                "drivers": list(self.risk.drivers),
                "note": self.risk.note,
            },
            "expected_moe": dict(sorted(self.expected_moe.items())),
            "confidence_milli": self.confidence_milli,
            "approval": {
                "required": self.approval_required,
                "reasons": list(self.approval_reasons),
            },
        }


@dataclass(frozen=True)
class CoaVerdict:
    """검증 결과 — 무엇을 버렸고 무엇을 강제했는지 함께 남긴다(모의 성공 금지, §6.3)."""

    coa: Coa
    problems: tuple[str, ...] = ()
    dropped_rationale: tuple[str, ...] = ()
    dropped_actions: int = 0
    trimmed: int = 0
    forced: tuple[str, ...] = ()
    coverage_milli: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def rationale_kept(self) -> int:
        return len(self.coa.rationale)


def _envelope(snapshot: FogOfWarSnapshot, *, index: int) -> dict[str, Any]:
    """모델이 비워 둔 명령 봉투를 관측 값으로 채운다. 틱·ID는 모델이 아니라 우리가 정한다."""
    tick = snapshot.tick
    offset = 0 if snapshot.side == "BLUE" else 500
    return {
        "order_id": f"ord-{tick:06d}-{offset + index:03d}",
        "side": snapshot.side,
        "issuer": ISSUER_BY_ROLE.get(str(snapshot.role), "COMMANDER"),
        "formation_id": None,
        "issued_at_tick": tick,
        "expires_at_tick": tick + ORDER_LIFETIME_TICKS,
        "priority": 1,
        "intent_ref": None if snapshot.intent is None else snapshot.intent.intent_id,
        "rationale": "coa",
    }


def _own_units(snapshot: FogOfWarSnapshot) -> Mapping[str, str]:
    """아군 부대 id → 제대 id. 없으면 `UNKNOWN_FORMATION`으로 접는다."""
    return {unit.unit_id: unit.formation_id for unit in snapshot.own_units}


def _action_from_dict(
    item: Mapping[str, Any],
    *,
    snapshot: FogOfWarSnapshot,
    index: int,
    own_units: Mapping[str, str],
    problems: list[str],
) -> CoaAction | None:
    """`actions[]` 한 항 → `CoaAction`. 명령 스키마가 틀리면 그 항만 버린다."""
    fields = {key: value for key, value in item.items() if key not in ACTION_EXTRA_KEYS}
    payload = {**_envelope(snapshot, index=index), **fields}
    unit_id = target_unit_id_from_fields(fields)
    if unit_id is not None:
        payload["formation_id"] = own_units.get(unit_id)
    try:
        order = parse_order(payload)
    except ValueError as exc:  # pydantic ValidationError도 ValueError다
        problems.append(f"actions[{index}]: {type(exc).__name__}")
        return None
    ref = item.get("ref")
    return CoaAction(
        order=order,
        ref=ref if isinstance(ref, str) and ref else None,
        target=_order_sector(order),
        unit_id=target_unit_id(order),
        formation_id=payload.get("formation_id"),
    )


def target_unit_id_from_fields(fields: Mapping[str, Any]) -> str | None:
    """명령 스키마를 짓기 전에 대상 부대 id를 읽는다 — 제대를 봉투에 적기 위해서다."""
    for key in ("unit_id", "battery_id", "supplier_id", "receiver_id", "spotter_id"):
        value = fields.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _order_sector(order: Order) -> tuple[int, int] | None:
    """이 명령이 겨누는 섹터 — ROE 제한 구역 판정의 입력이다."""
    name = TARGET_SECTOR_FIELDS.get(str(order.kind))
    if name is None:
        return None
    value = getattr(order, name, None)
    if isinstance(value, Sector):
        return value.x, value.y
    return None


def _rationale_from_dict(
    item: Mapping[str, Any], *, index: int, problems: list[str]
) -> Rationale | None:
    kind = item.get("kind")
    ref = item.get("ref")
    if not isinstance(kind, str) or kind not in RATIONALE_KINDS:
        problems.append(f"rationale[{index}]: unknown kind")
        return None
    if not isinstance(ref, str) or not ref:
        problems.append(f"rationale[{index}]: missing ref")
        return None
    return Rationale(
        id=_clamp_text(item.get("id"), 32) or f"r{index + 1}",
        kind=kind,
        ref=ref,
        claim=_clamp_text(item.get("claim"), CLAIM_MAX_CHARS),
    )


def _risk_from_payload(value: object) -> Risk:
    if not isinstance(value, Mapping):
        return Risk()
    level = value.get("level")
    drivers = value.get("drivers")
    kept: list[str] = []
    if isinstance(drivers, list | tuple):
        for item in drivers:
            if isinstance(item, str) and item:
                kept.append(item)
    return Risk(
        level=level if isinstance(level, str) and level in RISK_LEVELS else "low",
        drivers=tuple(kept[:MAX_RISK_DRIVERS]),
        note=_clamp_text(value.get("note"), NOTE_MAX_CHARS),
    )


def _intent_from_payload(value: object, snapshot: FogOfWarSnapshot) -> Intent:
    """의도 블록. 없으면 COP의 사령관 의도에서 **요약만** 가져온다(지어내지 않는다)."""
    if isinstance(value, Mapping):
        revision = value.get("revision")
        return Intent(
            statement=_clamp_text(value.get("statement"), INTENT_MAX_CHARS),
            revision=revision if isinstance(revision, int) else 0,
            priorities=_priority_refs(value.get("priorities")),
        )
    fallback = snapshot.intent
    if fallback is None:
        return Intent()
    return Intent(
        statement="",
        revision=0,
        priorities=tuple(f"obj:{objective_id}" for objective_id in fallback.objective_ids)[
            :MAX_PRIORITIES
        ],
    )


def _moe_from_payload(value: object) -> Mapping[str, int]:
    if not isinstance(value, Mapping):
        return {}
    kept: dict[str, int] = {}
    for key, item in value.items():
        if isinstance(key, str) and isinstance(item, int) and not isinstance(item, bool):
            kept[key] = max(-1000, min(1000, item))
    return kept


def parse(
    payload: object,
    *,
    snapshot: FogOfWarSnapshot,
    coa_id: str,
    seat_id: str | None = None,
) -> tuple[Coa, tuple[str, ...]]:
    """응답(봉투 또는 명령 배열) → (COA, 문제 목록). 스키마 문제는 버리지 않고 센다.

    봉투가 오면 `intent`·`rationale`·`risk`·`expected_moe`·`approval`을 읽고, 배열이 오면
    `from_orders`로 접는다(설계 §4.12). 어느 쪽이든 `coa_id`는 하네스가 정한다 — 모델이 준 id를
    믿으면 같은 id로 두 결정이 겹칠 수 있다.
    """
    problems: list[str] = []
    seat = seat_id or f"{snapshot.side}:{snapshot.role}"
    if isinstance(payload, list | tuple):
        list_actions, order_problems = _orders_from_items(
            payload, snapshot=snapshot, own_units=_own_units(snapshot)
        )
        problems.extend(order_problems)
        return (
            from_orders(list_actions, snapshot=snapshot, coa_id=coa_id, seat_id=seat),
            tuple(problems),
        )
    if not isinstance(payload, Mapping):
        return (
            from_orders((), snapshot=snapshot, coa_id=coa_id, seat_id=seat),
            ("response is neither a COA envelope nor an order array",),
        )
    items = payload.get("actions")
    if not isinstance(items, list | tuple):
        items = payload.get("orders")
    parsed_actions: list[CoaAction] = []
    if isinstance(items, list | tuple):
        own_units = _own_units(snapshot)
        for index, item in enumerate(items):
            if not isinstance(item, Mapping):
                problems.append(f"actions[{index}]: not an object")
                continue
            action = _action_from_dict(
                item, snapshot=snapshot, index=index, own_units=own_units, problems=problems
            )
            if action is not None:
                parsed_actions.append(action)
    else:
        problems.append("COA envelope has no actions array")
    rationale: list[Rationale] = []
    raw_rationale = payload.get("rationale")
    if isinstance(raw_rationale, list | tuple):
        for index, item in enumerate(raw_rationale):
            if not isinstance(item, Mapping):
                problems.append(f"rationale[{index}]: not an object")
                continue
            if len(rationale) >= MAX_RATIONALE:
                problems.append(f"rationale[{index}]: over max_rationale({MAX_RATIONALE})")
                continue
            item_value = _rationale_from_dict(item, index=index, problems=problems)
            if item_value is not None:
                rationale.append(item_value)
    approval = payload.get("approval")
    required = False
    reasons: tuple[str, ...] = ()
    if isinstance(approval, Mapping):
        required = bool(approval.get("required"))
        raw_reasons = approval.get("reasons")
        if isinstance(raw_reasons, list | tuple):
            reasons = tuple(
                item for item in raw_reasons if isinstance(item, str) and item in TRIGGER_KINDS
            )
    confidence = payload.get("confidence_milli")
    coa = Coa(
        coa_id=coa_id,
        side=snapshot.side,
        seat_id=seat,
        tick=snapshot.tick,
        intent=_intent_from_payload(payload.get("intent"), snapshot),
        actions=tuple(parsed_actions),
        rationale=tuple(rationale),
        risk=_risk_from_payload(payload.get("risk")),
        expected_moe=_moe_from_payload(payload.get("expected_moe")),
        confidence_milli=(max(0, min(1000, confidence)) if isinstance(confidence, int) else 0),
        approval_required=required,
        approval_reasons=reasons,
        source="envelope",
    )
    return coa, tuple(problems)


def _orders_from_items(
    items: Sequence[object],
    *,
    snapshot: FogOfWarSnapshot,
    own_units: Mapping[str, str],
) -> tuple[tuple[CoaAction, ...], tuple[str, ...]]:
    problems: list[str] = []
    actions: list[CoaAction] = []
    for index, item in enumerate(items):
        if not isinstance(item, Mapping):
            problems.append(f"orders[{index}]: not an object")
            continue
        action = _action_from_dict(
            item, snapshot=snapshot, index=index, own_units=own_units, problems=problems
        )
        if action is not None:
            actions.append(action)
    return tuple(actions), tuple(problems)


def from_orders(
    orders: Sequence[Order] | Sequence[CoaAction],
    *,
    snapshot: FogOfWarSnapshot,
    coa_id: str,
    seat_id: str | None = None,
) -> Coa:
    """명령 배열 → COA. 근거가 없는 응답은 **근거 없음으로** 남긴다(`coverage=0`)."""
    actions: list[CoaAction] = []
    own = _own_units(snapshot)
    for order in orders:
        if isinstance(order, CoaAction):
            actions.append(order)
            continue
        unit_id = target_unit_id(order)
        actions.append(
            CoaAction(
                order=order,
                ref=None,
                target=_order_sector(order),
                unit_id=unit_id,
                formation_id=None if unit_id is None else own.get(unit_id),
            )
        )
    return Coa(
        coa_id=coa_id,
        side=snapshot.side,
        seat_id=seat_id or f"{snapshot.side}:{snapshot.role}",
        tick=snapshot.tick,
        intent=_intent_from_payload(None, snapshot),
        actions=tuple(actions),
        source="orders",
    )


def _ref_exists(
    item: Rationale, *, snapshot: FogOfWarSnapshot, baked: BakedOntology | None
) -> bool:
    """근거 `ref`가 COP·baked에 실재하는가(N-28). 종류별로 보는 곳이 다르다."""
    if item.kind == "unit":
        return any(unit.unit_id == item.ref for unit in snapshot.own_units)
    if item.kind == "contact":
        return any(contact.track_id == item.ref for contact in snapshot.contacts)
    if item.kind == "obj":
        return any(objective.objective_id == item.ref for objective in snapshot.objectives)
    if item.kind == "msr":
        return any(route.route_id == item.ref for route in snapshot.supply)
    if item.kind == "tick":
        try:
            value = int(item.ref)
        except ValueError:
            return False
        return 0 <= value <= snapshot.tick
    if baked is None:
        return False
    if item.kind == "cap":
        return item.ref in baked.capability_of
    if item.kind == "band":
        return item.ref in baked.bands
    # `onto` — 능력 또는 병종 이름. `unit:`·`cap:` 접두사를 허용한다.
    name = item.ref.partition(":")[2] or item.ref
    return name in baked.capability_of or name in baked.unit_of


def triggers_by_action(
    coa: Coa,
    *,
    restricted_zones: Sequence[tuple[int, int]] = (),
    reserve_units: Sequence[str] = (),
    committed_reserve: Sequence[str] = (),
) -> tuple[tuple[str, ...], ...]:
    """**항 단위** 고영향 트리거(§4.4). `actions`와 같은 길이의 튜플을 돌려준다.

    보류는 항 하나에 걸린다 — 제한 구역을 겨눈 포격 하나가 움직임 명령 셋을 붙잡으면
    승인 지연이 지휘 전체를 멈춘다(I-15, R-24). 제대 일괄 철수는 COA 전체를 봐야 알 수 있으므로
    이 함수 안에서 한 번 세고, 해당 철수 항에만 붙인다.
    """
    zones = {(x, y) for x, y in restricted_zones}
    reserve = set(reserve_units)
    committed = set(committed_reserve)
    withdrawals: dict[str | None, int] = {}
    for action in coa.actions:
        if action.kind == "withdraw":
            withdrawals[action.formation_id] = withdrawals.get(action.formation_id, 0) + 1
    per_action: list[tuple[str, ...]] = []
    for action in coa.actions:
        fired: list[str] = []
        if action.kind in FIRE_KINDS and action.target is not None and action.target in zones:
            fired.append("fires_in_restricted_zone")
        if action.kind == "sortie":
            fired.append("sortie_commit")
        if action.kind == "jam":
            fired.append("ew_jamming")
        if action.kind == "withdraw" and withdrawals[action.formation_id] >= WITHDRAW_BATCH_MIN:
            fired.append("formation_withdraw")
        if (
            action.unit_id is not None
            and action.unit_id in reserve
            and action.unit_id not in committed
        ):
            fired.append("reserve_commit")
        per_action.append(tuple(trigger for trigger in TRIGGER_KINDS if trigger in fired))
    return tuple(per_action)


def coa_triggers(
    coa: Coa,
    *,
    restricted_zones: Sequence[tuple[int, int]] = (),
    reserve_units: Sequence[str] = (),
    committed_reserve: Sequence[str] = (),
    previous_priorities: Sequence[str] | None = None,
) -> tuple[str, ...]:
    """COA 전체의 트리거(§4.4). **하네스가** 정한다 — 에이전트 자기 신고에 맡기지 않는다.

    같은 COA면 같은 결과가 나온다(순수). `committed_reserve`(이미 투입된 예비대)와
    `previous_priorities`(직전 COA의 우선순위)는 호출자가 세션에서 넘긴다 — 후자가 없으면
    우선순위 변경은 판정하지 않는다(첫 COA는 비교 대상이 없다).
    """
    fired = {
        trigger
        for per in triggers_by_action(
            coa,
            restricted_zones=restricted_zones,
            reserve_units=reserve_units,
            committed_reserve=committed_reserve,
        )
        for trigger in per
    }
    if (
        previous_priorities is not None
        and coa.intent.priorities
        and tuple(previous_priorities) != coa.intent.priorities
    ):
        fired.add("objective_priority_change")
    return tuple(trigger for trigger in TRIGGER_KINDS if trigger in fired)


def validate(
    coa: Coa,
    *,
    snapshot: FogOfWarSnapshot,
    baked: BakedOntology | None = None,
    allowed_orders: Sequence[str] | None = None,
    max_orders: int | None = None,
    restricted_zones: Sequence[tuple[int, int]] = (),
    reserve_units: Sequence[str] = (),
    committed_reserve: Sequence[str] = (),
    previous_priorities: Sequence[str] | None = None,
    require_rationale: bool = False,
) -> CoaVerdict:
    """`coa.validate(cop, baked)` — 명령 정리 → 근거 실재성 → ROE 강제 → 상한(§4.3 검증 순서).

    `allowed_orders`·`max_orders`의 기본값은 **좌석 스펙**(`snapshot.allowed_orders`,
    `snapshot.max_orders`)이다. 없는 참조는 그 근거만 버리고, 명령 종류·부대가 틀린 항은 그 항만
    버린다. 근거가 하나도 남지 않으면 `coverage_milli=0`이고, `require_rationale`이면 `problems`에
    남는다.
    """
    problems: list[str] = []
    own = _own_units(snapshot)
    kinds = frozenset(snapshot.allowed_orders if allowed_orders is None else allowed_orders)
    limit = snapshot.max_orders if max_orders is None else max_orders

    kept_actions: list[CoaAction] = []
    dropped_actions = 0
    by_unit: dict[str | None, int] = {}
    for action in coa.actions:
        if kinds and action.kind not in kinds:
            problems.append(f"{action.order.order_id}: kind {action.kind} not allowed on this seat")
            dropped_actions += 1
            continue
        if action.unit_id is not None and action.unit_id not in own:
            problems.append(f"{action.order.order_id}: unit {action.unit_id} not in COP")
            dropped_actions += 1
            continue
        by_unit[action.unit_id] = len(kept_actions)
        kept_actions.append(action)
    # 같은 부대에 복수 명령 — 마지막 것만 남긴다(§4.3 검증 6).
    last_index = {unit: index for unit, index in by_unit.items() if unit is not None}
    deduped = [
        action
        for index, action in enumerate(kept_actions)
        if action.unit_id is None or last_index[action.unit_id] == index
    ]
    dropped_actions += len(kept_actions) - len(deduped)
    # `max_orders` 초과 — 우선순위가 낮은 항(큰 `priority`)부터 자른다(§4.3 검증 5).
    trimmed = 0
    if len(deduped) > limit:
        order_by_priority = sorted(
            range(len(deduped)),
            key=lambda index: (-deduped[index].order.priority, -index),
        )
        drop = set(order_by_priority[: len(deduped) - limit])
        deduped = [action for index, action in enumerate(deduped) if index not in drop]
        trimmed = len(drop)

    kept_rationale: list[Rationale] = []
    dropped_rationale: list[str] = []
    for item in coa.rationale:
        if _ref_exists(item, snapshot=snapshot, baked=baked):
            kept_rationale.append(item)
        else:
            dropped_rationale.append(f"{item.kind}:{item.ref}")
    ids = {item.id for item in kept_rationale}
    actions = tuple(
        CoaAction(
            order=action.order,
            ref=action.ref if action.ref in ids else None,
            target=action.target,
            unit_id=action.unit_id,
            formation_id=action.formation_id,
        )
        for action in deduped
    )
    reported = len(coa.rationale)
    coverage = 0 if reported == 0 else len(kept_rationale) * 1000 // reported
    if require_rationale and not kept_rationale:
        problems.append("no valid rationale reference")

    cleaned = Coa(
        coa_id=coa.coa_id,
        side=coa.side,
        seat_id=coa.seat_id,
        tick=coa.tick,
        intent=coa.intent,
        actions=actions,
        rationale=tuple(kept_rationale),
        risk=coa.risk,
        expected_moe=coa.expected_moe,
        confidence_milli=coa.confidence_milli,
        approval_required=coa.approval_required,
        approval_reasons=coa.approval_reasons,
        source=coa.source,
    )
    fired = coa_triggers(
        cleaned,
        restricted_zones=restricted_zones,
        reserve_units=reserve_units,
        committed_reserve=committed_reserve,
        previous_priorities=previous_priorities,
    )
    forced = tuple(trigger for trigger in fired if trigger in PRE_APPROVAL_TRIGGERS)
    reasons = tuple(
        trigger
        for trigger in TRIGGER_KINDS
        if trigger in forced or trigger in cleaned.approval_reasons
    )
    if reasons:
        cleaned = Coa(
            coa_id=cleaned.coa_id,
            side=cleaned.side,
            seat_id=cleaned.seat_id,
            tick=cleaned.tick,
            intent=cleaned.intent,
            actions=cleaned.actions,
            rationale=cleaned.rationale,
            risk=cleaned.risk,
            expected_moe=cleaned.expected_moe,
            confidence_milli=cleaned.confidence_milli,
            approval_required=True,
            approval_reasons=reasons,
            source=cleaned.source,
        )
    return CoaVerdict(
        coa=cleaned,
        problems=tuple(problems),
        dropped_rationale=tuple(dropped_rationale),
        dropped_actions=dropped_actions,
        trimmed=trimmed,
        forced=forced,
        coverage_milli=coverage,
    )


__all__ = [
    "ACTION_EXTRA_KEYS",
    "CLAIM_MAX_CHARS",
    "FIRE_KINDS",
    "MAX_PRIORITIES",
    "MAX_RATIONALE",
    "MAX_RISK_DRIVERS",
    "PRE_APPROVAL_TRIGGERS",
    "RATIONALE_KINDS",
    "RISK_LEVELS",
    "TRIGGER_KINDS",
    "Coa",
    "CoaAction",
    "CoaRisk",
    "CoaSource",
    "CoaVerdict",
    "Intent",
    "Rationale",
    "RationaleKind",
    "Risk",
    "TriggerKind",
    "coa_triggers",
    "from_orders",
    "parse",
    "triggers_by_action",
    "validate",
]
