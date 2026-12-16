"""인간 지휘관 입력 — 명령·오버라이드·승인 (SPEC §6.4·§7.3, H-1~H-6, P4-6).

요청 본문은 부록 B의 Order JSON이다. 봉투 값(`issuer`, `priority`, 틱, 만료)은 하네스가
채우므로 클라이언트가 조작할 수 없다. 판정은 `core.validate_order`가 하고, 여기서는 형태만
검증한다.

승인(`POST /matches/{id}/approval`)은 **COA의 보류 항**을 승인·기각·수정한다(설계 §4.5).
승인은 부대 잠금이 아니다 — 오퍼레이터는 AI 계획을 허가했을 뿐 조종을 인수하지 않았다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from ..core.ids import Side, UnitId


class HumanOrderRequest(BaseModel):
    """`POST /matches/{id}/orders` 본문."""

    model_config = ConfigDict(extra="forbid")

    side: Side = "BLUE"
    order: dict[str, Any] = Field(
        description="Order JSON(SPEC 부록 B). issuer/priority/틱/만료는 서버가 채운다."
    )


class OverrideRequest(BaseModel):
    """`POST /matches/{id}/override` 본문. 클릭으로 부대를 잡거나(Esc) 놓는다."""

    model_config = ConfigDict(extra="forbid")

    side: Side = "BLUE"
    unit_id: UnitId
    action: Literal["CLAIM", "RELEASE"] = "CLAIM"


class HumanCommandSink(Protocol):
    """매치 런타임이 만족하는 최소 인터페이스(서버 순환 import 방지)."""

    def submit_human_order(self, *, side: Side, payload: Mapping[str, Any]) -> dict[str, Any]: ...

    def claim_override(self, *, side: Side, unit_id: UnitId) -> dict[str, Any]: ...

    def release_override(self, *, unit_id: UnitId) -> dict[str, Any]: ...

    def approval_state(self, side: Side | None = None) -> dict[str, Any]: ...

    def resolve_approval(
        self,
        *,
        side: Side,
        coa_id: str,
        action: str,
        indexes: Sequence[int] | None = None,
        reject_reason: str | None = None,
    ) -> dict[str, Any]: ...


class ApprovalRequest(BaseModel):
    """`POST /matches/{id}/approval` 본문 — 보류 항의 승인·기각·수정(설계 §4.5)."""

    model_config = ConfigDict(extra="forbid")

    side: Side = "BLUE"
    coa_id: str = Field(min_length=4, max_length=32)
    action: Literal["approve", "reject", "modify"] = "approve"
    #: `modify`는 승인할 항만 고른다(부분 승인). 비우면 COA의 보류 항 전체다.
    indexes: list[int] | None = Field(default=None, max_length=12)
    #: 기각 사유 코드(§4.5) — 학습의 1급 신호다.
    reject_reason: (
        Literal["bad_intel", "roe_violation", "wrong_priority", "excessive_risk", "stale", "other"]
        | None
    ) = None


def submit_order(sink: HumanCommandSink, request: HumanOrderRequest) -> dict[str, Any]:
    return sink.submit_human_order(side=request.side, payload=request.order)


def apply_override(sink: HumanCommandSink, request: OverrideRequest) -> dict[str, Any]:
    if request.action == "RELEASE":
        return sink.release_override(unit_id=request.unit_id)
    return sink.claim_override(side=request.side, unit_id=request.unit_id)


def coa_state(sink: HumanCommandSink, *, side: Side | None = None) -> dict[str, Any]:
    """`GET /matches/{id}/coa` — 최신 COA와 승인 큐(설계 §4.8 ②·③)."""
    return sink.approval_state(side)


def resolve_approval(sink: HumanCommandSink, request: ApprovalRequest) -> dict[str, Any]:
    return sink.resolve_approval(
        side=request.side,
        coa_id=request.coa_id,
        action=request.action,
        indexes=request.indexes,
        reject_reason=request.reject_reason,
    )
