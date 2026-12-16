"""승인 큐 — 고영향 COA 항의 트리거·보류·승인·기각·만료·감사 (설계 §4.4·§4.5, N-29, P4-6).

지휘 결정은 **COA 하나**로 들어오고, 하네스는 그중 고영향 항목을 **엔진에 닿기 전에** 붙잡는다
(N-29, SD-10). 이 모듈이 지키는 것

- **트리거는 하네스가 정한다.** 에이전트 자기 신고(`approval.reasons`)는 올릴 수만 있고 내릴 수
  없다 — 판정은 `agents/league/coa.py`의 `triggers_by_action()`이 순수하게 하고, 여기서 정책을
  적용한다.
- **자동화 수준**(설계 §4.4, DQ-10): `A-0` 관찰(모든 COA 승인) / `A-1` 자동 실행 + 사후 검토 /
  `A-2` 고영향만 사전 승인(기본). `A-1`은 보류 대신 `auto_approved` 감사 행을 남긴다 — 통제를
  포기하는 것이 아니라 **사후 검토로 옮기는** 것이다.
- **승인 지연이 지휘를 멈추지 않는다**(I-15, R-24). 보류되지 않은 항은 같은 틱에 실행되고, 보류
  항은 `approval_timeout_ticks`(기본 60틱) 뒤 만료된다. `on_timeout="auto_approve"`면 만료 대신
  실행한다(브리프의 "시간 내 미응답 시 자동/보류").
- **감사는 틱으로 결정된다.** 행에는 `latency_ticks`만 싣고 벽시계 값은 넣지 않는다 — 같은 시드
  두 판의 `operator.jsonl`이 바이트 수준에서 같아야 한다(§6.4). 벽시계 지연은 지표에만 둔다.
- **승인은 잠금이 아니다.** 승인된 항은 `issuer=HUMAN`·`priority=0`으로 주입되지만 라우팅
  source가 `approval`이라 부대 잠금(H-2)을 걸지 않는다 — 오퍼레이터는 AI 계획을 허가했을 뿐
  조종을 인수하지 않았다.

산출물

- `runs/{id}/coa.{SIDE}.jsonl` — 결정별 COA 전문 + 검증 결과(버린 근거·강제 트리거·보류 수).
- `runs/{id}/operator.jsonl` — 승인·기각·수정·만료·사후 검토·통보 감사 행.
- `metrics.approval` — 보류/승인/기각/만료 수, 승인·기각률, 틱 지연 분포, 기각 사유.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..agents.league.coa import (
    PRE_APPROVAL_TRIGGERS,
    TRIGGER_KINDS,
    Coa,
    coa_triggers,
    from_orders,
    parse,
    triggers_by_action,
    validate,
)
from ..core.ids import Side
from ..core.orders import Order, target_unit_id
from ..core.snapshot import FogOfWarSnapshot
from .budget import SIDES

if TYPE_CHECKING:  # 런타임 순환 없이 타입만 빌린다.
    from .artifacts import ArtifactStore

#: 자동화 수준(설계 §4.4·§16.2 DQ-10). 숫자가 클수록 **덜** 묻는다 — A-0이 가장 엄격하다.
ApprovalPolicy = Literal["A-0", "A-1", "A-2"]
#: 보류 항이 시간 안에 답을 못 받았을 때(§4.5 `EXPIRED` 기본, 브리프의 자동 옵션).
TimeoutPolicy = Literal["expire", "auto_approve"]
#: 오퍼레이터 개입(§4.5).
OperatorAction = Literal["approve", "reject", "modify"]
#: 기각 사유 코드(§4.5) — 학습의 1급 신호다(§10.3).
RejectReason = Literal[
    "bad_intel",
    "roe_violation",
    "wrong_priority",
    "excessive_risk",
    "stale",
    "other",
]
#: 감사 행의 종류. `held`·`auto_approved`·`notice`는 사건, 나머지는 보류 항의 종결이다.
AuditEvent = Literal[
    "held",
    "approved",
    "modified",
    "rejected",
    "expired",
    "auto_approved",
    "notice",
]

APPROVAL_POLICIES: Final[tuple[ApprovalPolicy, ...]] = ("A-0", "A-1", "A-2")
REJECT_REASONS: Final[tuple[RejectReason, ...]] = (
    "bad_intel",
    "roe_violation",
    "wrong_priority",
    "excessive_risk",
    "stale",
    "other",
)
#: 감사 행 스키마 이름. `metrics.approval.schema`·`manifest.approval.schema`에 남는다.
APPROVAL_SCHEMA: Final[str] = "approval-v1"
#: COA 행 스키마 이름.
COA_SCHEMA: Final[str] = "coa-v1"
#: 기본 타임아웃(60틱 = 6초, §4.5).
DEFAULT_TIMEOUT_TICKS: Final[int] = 60
#: 종결 이벤트 — 보류 항 하나는 정확히 하나를 갖는다(감사 행 수 일치의 근거).
TERMINAL_EVENTS: Final[frozenset[str]] = frozenset({"approved", "modified", "rejected", "expired"})


class ApprovalSpec(BaseModel):
    """`match.toml`의 `[approval]` (설계 부록 A bundle `[approval]`의 하네스 몫).

    `restricted_zones`·`reserve_units`는 ROE 판정의 **데이터**다 — 시나리오·코어에 넣지 않는다
    (제한 구역은 작전 명령의 성질이지 전장의 성질이 아니다).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    #: 끄면 COA는 계속 기록하지만 아무것도 붙잡지 않는다(대조군).
    #:
    #: **기본값이 꺼짐인 이유**(P4-6): 켜면 고영향 항(소티·재밍·제한 구역 화력)이 오퍼레이터
    #: 없는 헤드리스 판에서 만료되어 지휘 결과가 달라진다 — 룰봇 기준선·레거시 3좌석 대조군의
    #: 해시가 바뀌고, 그 기준선은 "같은 코드면 같은 결과"의 닻이다. 그래서 P4-6은 계약·감사·큐를
    #: 넣고, 켜는 것은 매치·번들 설정으로 남긴다(켜면 정책 기본값은 A-2다 — DQ-10).
    #: 콘솔 모드(P4-9)의 운영 기본값을 A-2로 뒤집는 일은 기준선 재측정과 함께 별도 PR이다.
    enabled: bool = False
    policy: ApprovalPolicy = "A-2"
    timeout_ticks: int = Field(default=DEFAULT_TIMEOUT_TICKS, ge=1, le=1_200)
    on_timeout: TimeoutPolicy = "expire"
    #: 켤 트리거. 비우면 아무것도 붙잡지 않는다(고영향 정의를 설정이 정한다).
    triggers: tuple[str, ...] = (*PRE_APPROVAL_TRIGGERS, "objective_priority_change")
    #: ROE 제한 구역(섹터). 이 안을 겨누는 화력은 사전 승인 대상이다(§4.4).
    restricted_zones: tuple[tuple[int, int], ...] = ()
    #: 예비대 지정 부대 — 첫 투입이 `reserve_commit`이다.
    reserve_units: tuple[str, ...] = ()
    #: 근거 1개 이상을 요구할지(설계 bundle `[coa] require_rationale`).
    require_rationale: bool = False

    def enabled_triggers(self) -> tuple[str, ...]:
        """설정에 있는 트리거만, 설계 순서로 돌려준다(행·지표의 결정론)."""
        return tuple(trigger for trigger in TRIGGER_KINDS if trigger in self.triggers)

    def hold_triggers(self) -> frozenset[str]:
        """사전 승인을 거는 트리거 — 고영향 5종 중 켜진 것(통보형은 붙잡지 않는다)."""
        return frozenset(
            trigger for trigger in self.enabled_triggers() if trigger in PRE_APPROVAL_TRIGGERS
        )


@dataclass(frozen=True)
class HeldAction:
    """보류된 작전 항목 하나. `(coa_id, index)`가 승인·기각의 식별자다."""

    seq: int
    coa_id: str
    side: Side
    seat_id: str
    index: int
    ref: str | None
    kind: str
    order: Order
    triggers: tuple[str, ...]
    held_tick: int
    expires_tick: int


@dataclass(frozen=True)
class GateResult:
    """COA 하나를 게이트에 통과시킨 결과 — 실행할 항과 붙잡은 항을 나눠 준다."""

    coa: Coa
    admitted: tuple[Order, ...]
    held: tuple[HeldAction, ...]
    required: bool
    triggers: tuple[str, ...]
    problems: tuple[str, ...]
    dropped_rationale: tuple[str, ...]
    coverage_milli: int

    @property
    def held_count(self) -> int:
        return len(self.held)


def coa_id_for(tick: int, decision_seq: int) -> str:
    """결정 하나의 COA id. 틱·결정 번호에서 나오므로 같은 시드에서 언제나 같다(§4.3 예시 형식)."""
    return f"coa-{tick:06d}-{decision_seq + 1:02d}"


class ApprovalQueue:
    """한 매치의 승인 큐·감사 장부·COA 장부.

    `consider()`가 COA를 받아 실행 항과 보류 항을 나누고, `expire()`가 틱마다 만료를 닫는다.
    오퍼레이터의 승인·기각은 러너(서버)가 같은 잠금 안에서 부른다 — 큐 자체는 스레드를 모른다.
    """

    def __init__(self, spec: ApprovalSpec, *, match_id: str) -> None:
        self._spec = spec
        self._match_id = match_id
        self._pending: list[HeldAction] = []
        self._deliveries: list[tuple[int, int, Order]] = []
        self._rows: list[dict[str, Any]] = []
        self._coa_rows: dict[Side, list[dict[str, Any]]] = {side: [] for side in SIDES}
        self._seq = 0
        self._committed_reserve: set[str] = set()
        self._priorities: dict[Side, tuple[str, ...] | None] = {side: None for side in SIDES}
        self._last_rejected: dict[Side, bool] = {side: False for side in SIDES}
        self._counts: dict[str, int] = {
            "coas": 0,
            "actions": 0,
            "held": 0,
            "approved": 0,
            "modified": 0,
            "rejected": 0,
            "expired": 0,
            "auto_approved": 0,
            "notices": 0,
        }
        self._reject_reasons: dict[str, int] = {}
        self._latency_ticks: list[int] = []
        self._coverage_sum = 0
        self._coverage_n = 0
        self._closed = False

    # ---------- 조회 ----------

    @property
    def spec(self) -> ApprovalSpec:
        return self._spec

    @property
    def match_id(self) -> str:
        return self._match_id

    @property
    def policy(self) -> ApprovalPolicy:
        return self._spec.policy

    @property
    def closed(self) -> bool:
        return self._closed

    def pending(self, side: Side | None = None) -> tuple[HeldAction, ...]:
        if side is None:
            return tuple(self._pending)
        return tuple(item for item in self._pending if item.side == side)

    def pending_count(self, side: Side | None = None) -> int:
        """보류 중인 COA 항 수 — 라우터 입력 `approval_pending`의 실값이다(§8.1)."""
        return len(self.pending(side))

    def last_rejected(self, side: Side) -> bool:
        """직전에 오퍼레이터가 이 진영의 COA를 기각했는가 — 긴급도 `operator_override_last`."""
        return self._last_rejected[side]

    def pending_view(self) -> list[dict[str, Any]]:
        """`GET /matches/{id}/coa`의 승인 큐 블록. 순서는 보류 순서(결정적)다."""
        return [
            {
                "coa_id": item.coa_id,
                "side": item.side,
                "seat_id": item.seat_id,
                "action_index": item.index,
                "kind": item.kind,
                "ref": item.ref,
                "order_id": item.order.order_id,
                "triggers": list(item.triggers),
                "held_tick": item.held_tick,
                "expires_tick": item.expires_tick,
                "order": item.order.model_dump(mode="json"),
            }
            for item in self._pending
        ]

    def latest_coa(self, side: Side) -> dict[str, Any] | None:
        rows = self._coa_rows[side]
        return rows[-1] if rows else None

    # ---------- 게이트 ----------

    def consider(
        self,
        *,
        payload: object | None = None,
        orders: Sequence[Order] = (),
        snapshot: FogOfWarSnapshot,
        side: Side,
        seat_id: str,
        decision_seq: int,
        tick: int,
    ) -> GateResult:
        """응답(COA 봉투·명령 배열) → 검증 → 보류/실행 분리 → COA 행 기록.

        `payload`가 봉투면 그 근거·리스크를 읽고, 없으면 `orders` 배열을 COA로 접는다(§4.12).
        `enabled=false`면 검증·기록만 하고 아무것도 붙잡지 않는다. `A-0`은 모든 항을, `A-2`는
        고영향 트리거가 걸린 항만, `A-1`은 아무것도 붙잡지 않고 사후 검토 행만 남긴다.
        """
        coa_id = coa_id_for(tick, decision_seq)
        if payload is None:
            parsed = from_orders(orders, snapshot=snapshot, coa_id=coa_id, seat_id=seat_id)
            problems: tuple[str, ...] = ()
        else:
            parsed, problems = parse(payload, snapshot=snapshot, coa_id=coa_id, seat_id=seat_id)
        verdict = validate(
            parsed,
            snapshot=snapshot,
            baked=snapshot.baked,
            restricted_zones=self._spec.restricted_zones,
            reserve_units=self._spec.reserve_units,
            committed_reserve=tuple(sorted(self._committed_reserve)),
            previous_priorities=self._priorities[side],
            require_rationale=self._spec.require_rationale,
        )
        coa = verdict.coa
        per_action = triggers_by_action(
            coa,
            restricted_zones=self._spec.restricted_zones,
            reserve_units=self._spec.reserve_units,
            committed_reserve=tuple(sorted(self._committed_reserve)),
        )
        notices = tuple(
            coa_triggers(
                coa,
                previous_priorities=self._priorities[side],
            )
        )
        hold = self._spec.hold_triggers()
        audit_only = hold | ({"objective_priority_change"} & set(self._spec.enabled_triggers()))
        held: list[HeldAction] = []
        admitted: list[Order] = []
        for index, action in enumerate(coa.actions):
            fired = tuple(
                trigger for trigger in per_action[index] if trigger in hold and self._spec.enabled
            )
            review = tuple(
                trigger
                for trigger in per_action[index]
                if trigger in audit_only and self._spec.enabled
            )
            if self._spec.enabled and self._spec.policy == "A-1" and review:
                self._audit(
                    tick=tick,
                    event="auto_approved",
                    side=side,
                    seat_id=seat_id,
                    coa_id=coa_id,
                    index=index,
                    kind=action.kind,
                    order_id=action.order.order_id,
                    triggers=review,
                    source="policy",
                )
                self._counts["auto_approved"] += 1
            should_hold = self._spec.enabled and (
                self._spec.policy == "A-0" or (self._spec.policy == "A-2" and bool(fired))
            )
            if not should_hold:
                admitted.append(action.order)
                continue
            reasons = fired if fired else tuple(trigger for trigger in review if trigger in hold)
            held.append(
                HeldAction(
                    seq=self._next_seq(),
                    coa_id=coa_id,
                    side=side,
                    seat_id=seat_id,
                    index=index,
                    ref=action.ref,
                    kind=action.kind,
                    order=action.order,
                    triggers=reasons,
                    held_tick=tick,
                    expires_tick=tick + self._spec.timeout_ticks,
                )
            )
        for item in held:
            self._audit(
                tick=tick,
                event="held",
                side=side,
                seat_id=seat_id,
                coa_id=coa_id,
                index=item.index,
                kind=item.kind,
                order_id=item.order.order_id,
                triggers=item.triggers,
                source="policy",
                held_tick=item.held_tick,
                expires_tick=item.expires_tick,
            )
            self._counts["held"] += 1
        for trigger in tuple(
            trigger
            for trigger in notices
            if trigger not in PRE_APPROVAL_TRIGGERS
            and trigger in self._spec.enabled_triggers()
            and self._spec.enabled
        ):
            self._audit(
                tick=tick,
                event="notice",
                side=side,
                seat_id=seat_id,
                coa_id=coa_id,
                index=-1,
                kind="",
                order_id="",
                triggers=(trigger,),
                source="policy",
            )
            self._counts["notices"] += 1
        self._pending.extend(held)
        self._counts["coas"] += 1
        self._counts["actions"] += len(coa.actions)
        self._coverage_sum += verdict.coverage_milli
        self._coverage_n += 1
        self._priorities[side] = coa.intent.priorities
        # 예비대 투입은 **집행된 항**에서만 확정된다(N-29, #26). 제출 시점에 넣으면 보류 중·기각 후
        # ·만료 후 재제출된 같은 부대가 `reserve_commit`을 못 받고 승인 없이 엔진에 닿는다.
        for order in admitted:
            self._commit_reserve(order)
        self._coa_rows[side].append(
            {
                "schema": COA_SCHEMA,
                "match_id": self._match_id,
                "coa_id": coa_id,
                "side": side,
                "seat_id": seat_id,
                "decision_seq": decision_seq,
                "tick": tick,
                **coa.as_dict(),
                "verdict": {
                    "problems": [*problems, *verdict.problems],
                    "dropped_rationale": list(verdict.dropped_rationale),
                    "dropped_actions": verdict.dropped_actions,
                    "trimmed": verdict.trimmed,
                    "forced": list(verdict.forced),
                    "coverage_milli": verdict.coverage_milli,
                    "approval_held": len(held),
                    "executed": len(admitted),
                },
            }
        )
        return GateResult(
            coa=coa,
            admitted=tuple(admitted),
            held=tuple(held),
            required=bool(coa.approval_required),
            triggers=coa.approval_reasons,
            problems=(*problems, *verdict.problems),
            dropped_rationale=verdict.dropped_rationale,
            coverage_milli=verdict.coverage_milli,
        )

    # ---------- 오퍼레이터 ----------

    def resolve(
        self,
        *,
        side: Side,
        coa_id: str,
        action: OperatorAction,
        tick: int,
        indexes: Sequence[int] | None = None,
        reject_reason: RejectReason | None = None,
    ) -> dict[str, Any]:
        """승인·기각·수정. 보류 항을 종결하고(승인은 주입 대기열에 넣는다) 감사 행을 남긴다."""
        if self._closed:
            raise RuntimeError("approval queue is closed")
        wanted = None if indexes is None else set(indexes)
        targets = [
            item
            for item in self._pending
            if item.side == side
            and item.coa_id == coa_id
            and (wanted is None or item.index in wanted)
        ]
        if not targets:
            raise KeyError(f"no pending action for {side} {coa_id}")
        closed = {item.seq for item in targets}
        self._pending = [item for item in self._pending if item.seq not in closed]
        if action == "reject":
            reason: RejectReason = "other" if reject_reason is None else reject_reason
            for item in targets:
                self._close_item(
                    item, event="rejected", tick=tick, reason=reason, source="operator"
                )
                self._counts["rejected"] += 1
                self._reject_reasons[reason] = self._reject_reasons.get(reason, 0) + 1
            self._last_rejected[side] = True
        elif action == "approve":
            for item in targets:
                self._close_item(item, event="approved", tick=tick, reason=None, source="operator")
                self._deliveries.append((tick, item.seq, item.order))
                self._counts["approved"] += 1
            self._last_rejected[side] = False
        else:
            for item in targets:
                self._close_item(item, event="modified", tick=tick, reason=None, source="operator")
                self._deliveries.append((tick, item.seq, item.order))
                self._counts["modified"] += 1
            self._last_rejected[side] = False
        return {
            "coa_id": coa_id,
            "side": side,
            "action": action,
            "resolved": len(targets),
            "tick": tick,
            "pending": self.pending_count(side),
        }

    def expire(self, tick: int) -> tuple[HeldAction, ...]:
        """만료 틱이 지난 보류 항을 닫는다. `on_timeout="auto_approve"`면 대신 실행 대기열로."""
        due = sorted(
            (item for item in self._pending if item.expires_tick <= tick),
            key=lambda item: item.seq,
        )
        if not due:
            return ()
        self._pending = [item for item in self._pending if item.expires_tick > tick]
        for item in due:
            if self._spec.on_timeout == "auto_approve":
                self._close_item(
                    item, event="auto_approved", tick=tick, reason=None, source="timeout"
                )
                self._deliveries.append((tick, item.seq, item.order))
                self._counts["auto_approved"] += 1
                continue
            self._close_item(item, event="expired", tick=tick, reason=None, source="timeout")
            self._counts["expired"] += 1
        return tuple(due)

    def drain(self, tick: int) -> tuple[Order, ...]:
        """승인된 항 중 집행 시점이 된 것을 꺼낸다 — `(tick, seq)` 고정 순서(결정론)."""
        due = [item for item in self._deliveries if item[0] <= tick]
        if not due:
            return ()
        self._deliveries = [item for item in self._deliveries if item[0] > tick]
        due.sort(key=lambda item: (item[0], item[1]))
        for item in due:
            self._commit_reserve(item[2])
        return tuple(item[2] for item in due)

    def close(self, tick: int) -> None:
        """매치 종료 — 남은 보류 항을 만료로 닫는다(절단을 숨기지 않는다)."""
        if self._closed:
            return
        for item in sorted(self._pending, key=lambda entry: entry.seq):
            self._close_item(item, event="expired", tick=tick, reason=None, source="match_end")
            self._counts["expired"] += 1
        self._pending = []
        self._closed = True

    # ---------- 산출물 ----------

    def coa_jsonl(self, side: Side) -> str:
        """`coa.{SIDE}.jsonl` — 결정별 COA 전문(설계 §12.1)."""
        lines = [
            json.dumps(row, ensure_ascii=False, sort_keys=True) for row in self._coa_rows[side]
        ]
        return "".join(line + "\n" for line in lines)

    def operator_jsonl(self) -> str:
        lines = [json.dumps(row, ensure_ascii=False, sort_keys=True) for row in self._rows]
        return "".join(line + "\n" for line in lines)

    def digest(self, side: Side) -> str:
        return hashlib.sha256(self.coa_jsonl(side).encode("utf-8")).hexdigest()

    def audit_digest(self) -> str:
        return hashlib.sha256(self.operator_jsonl().encode("utf-8")).hexdigest()

    def coa_rows(self, side: Side) -> tuple[dict[str, Any], ...]:
        return tuple(self._coa_rows[side])

    def audit_rows(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._rows)

    def summary(self) -> dict[str, Any]:
        """`metrics.approval` — 보류/승인/기각/만료·지연(틱)·근거 충실도·기각 사유."""
        counts = dict(sorted(self._counts.items()))
        resolved = counts["approved"] + counts["modified"] + counts["rejected"] + counts["expired"]
        latencies = sorted(self._latency_ticks)
        return {
            "schema": APPROVAL_SCHEMA,
            "enabled": self._spec.enabled,
            "policy": self._spec.policy,
            "timeout_ticks": self._spec.timeout_ticks,
            "on_timeout": self._spec.on_timeout,
            "triggers": list(self._spec.enabled_triggers()),
            "restricted_zones": [[x, y] for x, y in self._spec.restricted_zones],
            "reserve_units": list(self._spec.reserve_units),
            **counts,
            "pending": len(self._pending),
            "resolved": resolved,
            "approval_rate": (
                round((counts["approved"] + counts["modified"]) / resolved, 4) if resolved else None
            ),
            "reject_rate": round(counts["rejected"] / resolved, 4) if resolved else None,
            "expired_rate": round(counts["expired"] / resolved, 4) if resolved else None,
            "reject_reasons": dict(sorted(self._reject_reasons.items())),
            "rationale_coverage_milli": (
                self._coverage_sum // self._coverage_n if self._coverage_n else None
            ),
            "latency_ticks_p50": _percentile(latencies, 50) if latencies else None,
            "latency_ticks_p95": _percentile(latencies, 95) if latencies else None,
            "digest": {side: self.digest(side) for side in SIDES},
            "audit_digest": self.audit_digest(),
        }

    def side_summary(self, side: Side) -> dict[str, Any]:
        """한 진영만 센 요약 — `fog` 콘솔이 상대의 승인 수치를 보지 않게(I-6).

        전역 `summary()`와 달리 `digest`·`audit_digest`가 없다. 해시는 내용을 감추지만
        "상대와 같은가/다른가"를 말해 주는 통로가 된다 — 가린 값을 넣는 대신 만들지 않는다.
        """
        rows = [row for row in self._rows if row.get("side") == side]
        counts: dict[str, int] = {
            "coas": len(self._coa_rows[side]),
            "actions": sum(len(row.get("actions") or ()) for row in self._coa_rows[side]),
            "held": 0,
            "approved": 0,
            "modified": 0,
            "rejected": 0,
            "expired": 0,
            "auto_approved": 0,
            "notices": 0,
        }
        reject_reasons: dict[str, int] = {}
        latencies: list[int] = []
        for row in rows:
            event = str(row.get("event"))
            if event == "notice":
                counts["notices"] += 1
            elif event in counts:
                counts[event] += 1
            reason = row.get("reject_reason")
            if event == "rejected" and isinstance(reason, str):
                reject_reasons[reason] = reject_reasons.get(reason, 0) + 1
            latency = row.get("latency_ticks")
            if isinstance(latency, int):
                latencies.append(latency)
        resolved = counts["approved"] + counts["modified"] + counts["rejected"] + counts["expired"]
        coverage = [
            int(block["coverage_milli"])
            for block in (row.get("verdict") for row in self._coa_rows[side] if row.get("verdict"))
            if isinstance(block, Mapping) and "coverage_milli" in block
        ]
        coverages = sorted(latencies)
        return {
            "schema": APPROVAL_SCHEMA,
            "side": side,
            "enabled": self._spec.enabled,
            "policy": self._spec.policy,
            "timeout_ticks": self._spec.timeout_ticks,
            **counts,
            "pending": self.pending_count(side),
            "resolved": resolved,
            "reject_reasons": dict(sorted(reject_reasons.items())),
            "rationale_coverage_milli": (sum(coverage) // len(coverage) if coverage else None),
            "latency_ticks_p50": _percentile(coverages, 50) if coverages else None,
            "latency_ticks_p95": _percentile(coverages, 95) if coverages else None,
        }

    # ---------- 내부 ----------

    def _commit_reserve(self, order: Order) -> None:
        """집행된 항의 부대가 예비대면 첫 투입으로 확정한다 — 이후 COA는 `reserve_commit`을
        받지 않는다.

        호출 지점은 둘뿐이다: 미보류로 즉시 실행된 항(`consider`)과 승인·수정 후 `drain`으로
        집행된 항. 보류·기각·만료는 집행이 아니므로 여기에 오지 않는다(N-29, #26).
        """
        # `action.unit_id`(트리거 판정)와 같은 함수를 쓴다 — 포격(`battery_id`)·보급(`supplier_id`)
        # 주문은 `unit_id`가 없어서 `getattr(order, "unit_id")`로는 예비대를 확정하지 못했다(#37).
        unit_id = target_unit_id(order)
        if isinstance(unit_id, str) and unit_id in self._spec.reserve_units:
            self._committed_reserve.add(unit_id)

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq - 1

    def _close_item(
        self,
        item: HeldAction,
        *,
        event: AuditEvent,
        tick: int,
        reason: RejectReason | None,
        source: str,
    ) -> None:
        self._latency_ticks.append(max(0, tick - item.held_tick))
        self._audit(
            tick=tick,
            event=event,
            side=item.side,
            seat_id=item.seat_id,
            coa_id=item.coa_id,
            index=item.index,
            kind=item.kind,
            order_id=item.order.order_id,
            triggers=item.triggers,
            source=source,
            held_tick=item.held_tick,
            expires_tick=item.expires_tick,
            reject_reason=reason,
        )

    def _audit(
        self,
        *,
        tick: int,
        event: AuditEvent,
        side: Side,
        seat_id: str,
        coa_id: str,
        index: int,
        kind: str,
        order_id: str,
        triggers: Sequence[str],
        source: str,
        held_tick: int | None = None,
        expires_tick: int | None = None,
        reject_reason: RejectReason | None = None,
    ) -> None:
        """감사 행 하나. 벽시계 값은 넣지 않는다 — 같은 시드 두 판이 같은 바이트가 되어야 한다."""
        self._rows.append(
            {
                "match_id": self._match_id,
                "seq": len(self._rows),
                "tick": tick,
                "event": event,
                "side": side,
                "seat_id": seat_id,
                "coa_id": coa_id,
                "action_index": index,
                "kind": kind,
                "order_id": order_id,
                "triggers": list(triggers),
                "policy": self._spec.policy,
                "source": source,
                "reject_reason": reject_reason,
                "held_tick": held_tick,
                "expires_tick": expires_tick,
                "latency_ticks": (
                    None if event == "held" or held_tick is None else max(0, tick - held_tick)
                ),
            }
        )


def _percentile(values: Sequence[int], q: int) -> int:
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) * q // 100]


@dataclass(frozen=True)
class ApprovalVerification:
    """감사 행 수 일치 검증 결과(설계 §13 P4-6 '승인·기각 감사 행 수 일치')."""

    ok: bool
    held: int
    resolved: int
    coa_rows: int
    problems: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "held": self.held,
            "resolved": self.resolved,
            "coa_rows": self.coa_rows,
            "problems": list(self.problems),
        }


def verify_approval(store: ArtifactStore) -> ApprovalVerification:
    """`operator.jsonl`·`coa.{SIDE}.jsonl`·`routing.jsonl`의 승인 감사가 서로 맞는지 본다.

    세 가지를 본다: ① 보류 항 하나에 종결 이벤트가 정확히 하나 ② 라우팅 행의
    `approval_held` 합 == `held` 감사 행 수 ③ 라우팅 행의 `coa_id`가 COA 행에 실재한다.
    """
    problems: list[str] = []
    operator = list(store.read_operator())
    coa_index = {(side, str(row["coa_id"])) for side in SIDES for row in store.read_coa(side)}
    routing = store.read_routing()
    held_rows = [row for row in operator if row["event"] == "held"]
    terminal: dict[tuple[str, str, int], list[str]] = {}
    for row in operator:
        if row["event"] not in TERMINAL_EVENTS:
            continue
        key = (str(row["side"]), str(row["coa_id"]), int(row["action_index"]))
        terminal.setdefault(key, []).append(str(row["event"]))
    for row in held_rows:
        key = (str(row["side"]), str(row["coa_id"]), int(row["action_index"]))
        events = terminal.get(key, [])
        if len(events) != 1:
            problems.append(f"{key[1]}#{key[2]}: {len(events)} terminal events for one held action")
    held_from_routing = 0
    for row in routing:
        held_from_routing += int(row.get("approval_held", 0))
        coa_id = str(row.get("coa_id") or "")
        if coa_id and (str(row["side"]), coa_id) not in coa_index:
            problems.append(f"{row['side']}#{row['decision_seq']}: coa {coa_id} has no coa row")
    if held_from_routing != len(held_rows):
        problems.append(
            f"routing approval_held {held_from_routing} != operator held rows {len(held_rows)}"
        )
    return ApprovalVerification(
        ok=not problems,
        held=len(held_rows),
        resolved=sum(len(events) for events in terminal.values()),
        coa_rows=len(coa_index),
        problems=tuple(problems[:20]),
    )


def gate_summary(rows: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """라우팅 행에서 승인 관련 계수만 접는다 — 매니페스트·리포트용 요약."""
    return {
        "coas": sum(1 for row in rows if row.get("coa_id")),
        "required": sum(1 for row in rows if row.get("approval_required")),
        "held": sum(int(row.get("approval_held", 0)) for row in rows),
    }
