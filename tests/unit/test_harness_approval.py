"""단위: 승인 큐 — A-0/A-1/A-2, 만료·승인·기각·수정, 감사 행 수 (설계 §4.4·§4.5, N-29, P4-6).

핵심 계약

1. **미보류 항은 즉시 실행된다**(I-15). 보류는 고영향 항 하나에만 걸린다.
2. **만료는 틱으로 결정된다**(기본 60틱). 행에는 `latency_ticks`만 있고 벽시계 값이 없다.
3. **보류 항 하나에 종결 이벤트가 정확히 하나** — 감사 행 수가 곧 보류 수다.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from commandgrid.core.snapshot import FogOfWarSnapshot, build_snapshot
from commandgrid.harness.approval import (
    ApprovalQueue,
    ApprovalSpec,
    coa_id_for,
)
from commandgrid.harness.seat import C2_MAX_ORDERS, C2_ORDERS
from commandgrid.scenarios import build_beachhead_scenario

BLUE_UNIT = "BLU-INF-101"
BLUE_ART = "BLU-ART-101"
BLUE_SUP = "BLU-SUP-101"
OBJECTIVE = "OBJ-RG-02"
ZONE = (9, 7)


def _snapshot(seed: int = 7) -> FogOfWarSnapshot:
    world = build_beachhead_scenario(seed=seed)
    return build_snapshot(
        world,
        "BLUE",
        "COMMANDER",
        allowed_orders=C2_ORDERS,
        max_orders=C2_MAX_ORDERS,
        valid_ticks=20,
    )


def _envelope(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "intent": {"statement": "hold", "revision": 1, "priorities": [f"obj:{OBJECTIVE}"]},
        "actions": [
            {"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 6, "y": 10}},
            {"kind": "support_fire", "battery_id": BLUE_ART, "target": {"x": 9, "y": 7}},
        ],
        "rationale": [{"id": "r1", "kind": "obj", "ref": OBJECTIVE, "claim": "hold"}],
    }
    payload.update(overrides)
    return payload


def _queue(
    *, policy: str = "A-2", tick: int = 1200, enabled: bool = True, **overrides: Any
) -> ApprovalQueue:
    spec = ApprovalSpec(
        enabled=enabled,
        policy=policy,  # type: ignore[arg-type]
        restricted_zones=[ZONE],
        **overrides,
    )
    return ApprovalQueue(spec, match_id="m-s7-approval")


def _consider(
    queue: ApprovalQueue,
    *,
    payload: Any | None = None,
    tick: int = 1200,
    seq: int = 0,
    snapshot: FogOfWarSnapshot | None = None,
):
    view = _snapshot() if snapshot is None else snapshot
    return queue.consider(
        payload=_envelope() if payload is None else payload,
        snapshot=view,
        side="BLUE",
        seat_id="BLUE:TOC-C2",
        decision_seq=seq,
        tick=tick,
    )


def _rows(queue: ApprovalQueue, event: str) -> list[dict[str, Any]]:
    return [row for row in queue.audit_rows() if row["event"] == event]


# ---------- 자동화 수준 ----------


def test_a2_holds_only_the_triggered_action_and_executes_the_rest() -> None:
    queue = _queue(policy="A-2")
    result = _consider(queue)
    assert [order.kind for order in result.admitted] == ["move"]
    assert [item.kind for item in result.held] == ["support_fire"]
    assert result.held[0].triggers == ("fires_in_restricted_zone",)
    assert result.held[0].expires_tick == 1200 + 60
    assert result.required is True
    assert queue.pending_count("BLUE") == 1


def test_a0_holds_every_action_of_the_coa() -> None:
    queue = _queue(policy="A-0")
    result = _consider(queue)
    assert result.admitted == ()
    assert len(result.held) == 2
    assert queue.pending_count("BLUE") == 2
    assert len(_rows(queue, "held")) == 2


def test_a1_auto_executes_and_leaves_post_hoc_audit_rows() -> None:
    queue = _queue(policy="A-1")
    result = _consider(queue)
    assert len(result.admitted) == 2
    assert result.held == ()
    assert queue.pending_count("BLUE") == 0
    auto = _rows(queue, "auto_approved")
    assert len(auto) == 1
    assert auto[0]["triggers"] == ["fires_in_restricted_zone"]
    assert auto[0]["source"] == "policy"
    assert queue.summary()["auto_approved"] == 1


def test_disabled_still_records_the_coa_but_holds_nothing() -> None:
    queue = _queue(enabled=False)
    result = _consider(queue)
    assert len(result.admitted) == 2
    assert result.held == ()
    assert queue.coa_rows("BLUE")
    assert queue.audit_rows() == ()


def test_notice_row_for_objective_priority_change() -> None:
    queue = _queue(policy="A-2")
    _consider(queue, seq=0)
    _consider(
        queue,
        payload=_envelope(
            intent={"statement": "shift", "revision": 2, "priorities": ["msr:msr-blue-lz"]}
        ),
        tick=1250,
        seq=1,
    )
    notices = _rows(queue, "notice")
    assert len(notices) == 1
    assert notices[0]["triggers"] == ["objective_priority_change"]
    # 통보는 붙잡지 않는다 — 고영향 사전 승인 트리거가 아니다(§4.4).
    assert notices[0]["event"] == "notice"


# ---------- 만료 ----------


def test_timeout_expires_held_action_at_the_configured_tick() -> None:
    queue = _queue(policy="A-2", timeout_ticks=60)
    _consider(queue, tick=1200)
    assert queue.expire(1259) == ()
    expired = queue.expire(1260)
    assert [item.kind for item in expired] == ["support_fire"]
    assert queue.pending_count("BLUE") == 0
    rows = _rows(queue, "expired")
    assert len(rows) == 1
    assert rows[0]["tick"] == 1260
    assert rows[0]["latency_ticks"] == 60
    assert rows[0]["source"] == "timeout"
    assert queue.summary()["expired"] == 1


def test_on_timeout_auto_approve_delivers_instead_of_expiring() -> None:
    queue = _queue(policy="A-2", on_timeout="auto_approve")
    _consider(queue, tick=1200)
    queue.expire(1260)
    assert _rows(queue, "expired") == []
    assert len(_rows(queue, "auto_approved")) == 1
    delivered = queue.drain(1260)
    assert [order.kind for order in delivered] == ["support_fire"]
    assert queue.drain(1261) == ()


# ---------- 오퍼레이터 ----------


def test_approve_delivers_the_held_action_and_clears_pending() -> None:
    queue = _queue(policy="A-2")
    result = _consider(queue)
    coa_id = result.held[0].coa_id
    ack = queue.resolve(side="BLUE", coa_id=coa_id, action="approve", tick=1210)
    assert ack["resolved"] == 1
    assert ack["pending"] == 0
    approved = _rows(queue, "approved")
    assert approved[0]["latency_ticks"] == 10
    assert [order.order_id for order in queue.drain(1210)] == [result.held[0].order.order_id]
    assert queue.last_rejected("BLUE") is False


def test_reject_records_reason_and_marks_operator_override() -> None:
    queue = _queue(policy="A-2")
    result = _consider(queue)
    queue.resolve(
        side="BLUE",
        coa_id=result.held[0].coa_id,
        action="reject",
        tick=1215,
        reject_reason="roe_violation",
    )
    rejected = _rows(queue, "rejected")
    assert rejected[0]["reject_reason"] == "roe_violation"
    assert queue.last_rejected("BLUE") is True
    assert queue.summary()["reject_reasons"] == {"roe_violation": 1}
    assert queue.drain(1215) == ()


def test_modify_with_indexes_records_modified() -> None:
    queue = _queue(policy="A-0")
    result = _consider(queue)
    coa_id = result.held[0].coa_id
    ack = queue.resolve(side="BLUE", coa_id=coa_id, action="modify", tick=1211, indexes=[0])
    assert ack["resolved"] == 1
    assert queue.pending_count("BLUE") == 1  # 나머지 항은 아직 보류다
    assert _rows(queue, "modified")[0]["action_index"] == 0
    assert [order.kind for order in queue.drain(1211)] == ["move"]


def test_resolve_unknown_coa_raises_key_error() -> None:
    queue = _queue(policy="A-2")
    _consider(queue)
    try:
        queue.resolve(side="BLUE", coa_id="coa-999999-99", action="approve", tick=1201)
    except KeyError as exc:
        assert "coa-999999-99" in str(exc)
    else:  # pragma: no cover - 방어
        raise AssertionError("expected KeyError")


def test_close_expires_what_is_still_pending() -> None:
    queue = _queue(policy="A-2")
    _consider(queue, tick=1200)
    queue.close(1400)
    assert queue.pending_count() == 0
    assert _rows(queue, "expired")[-1]["tick"] == 1400
    assert queue.closed is True


# ---------- 감사·산출물 ----------


def test_audit_rows_carry_no_wall_clock_and_repeat_byte_identically() -> None:
    first = _queue(policy="A-2")
    second = _queue(policy="A-2")
    for queue in (first, second):
        result = _consider(queue, tick=1200)
        queue.resolve(
            side="BLUE",
            coa_id=result.held[0].coa_id,
            action="reject",
            tick=1230,
            reject_reason="excessive_risk",
        )
        queue.close(1500)
    assert first.operator_jsonl() == second.operator_jsonl()
    assert first.coa_jsonl("BLUE") == second.coa_jsonl("BLUE")
    payload = json.loads(first.operator_jsonl().splitlines()[0])
    assert set(payload) == {
        "match_id",
        "seq",
        "tick",
        "event",
        "side",
        "seat_id",
        "coa_id",
        "action_index",
        "kind",
        "order_id",
        "triggers",
        "policy",
        "source",
        "reject_reason",
        "held_tick",
        "expires_tick",
        "latency_ticks",
    }
    assert payload["latency_ticks"] is None  # `held` 행은 지연이 없다


def test_summary_reports_rates_coverage_and_digests() -> None:
    queue = _queue(policy="A-2")
    _consider(queue, tick=1200, seq=0)
    # 근거 1개는 실재하지 않는다 — 커버리지가 정직하게 깎인다.
    _consider(
        queue,
        payload=_envelope(rationale=[{"id": "r1", "kind": "contact", "ref": "T-404"}]),
        tick=1250,
        seq=1,
    )
    summary = queue.summary()
    assert summary["schema"] == "approval-v1"
    assert summary["policy"] == "A-2"
    assert summary["coas"] == 2
    assert summary["held"] == 2
    assert summary["rationale_coverage_milli"] == 500
    assert summary["digest"]["BLUE"] == queue.digest("BLUE")
    assert summary["audit_digest"] == queue.audit_digest()


def test_coa_rows_join_to_the_decision_and_carry_the_verdict() -> None:
    queue = _queue(policy="A-2")
    _consider(queue, tick=1200, seq=3)
    row = queue.coa_rows("BLUE")[0]
    assert row["coa_id"] == coa_id_for(1200, 3)
    assert row["decision_seq"] == 3
    assert row["verdict"]["approval_held"] == 1
    assert row["verdict"]["executed"] == 1
    assert row["verdict"]["forced"] == ["fires_in_restricted_zone"]
    assert row["actions"][1]["kind"] == "support_fire"


def test_pending_count_is_the_router_input() -> None:
    queue = _queue(policy="A-2")
    assert queue.pending_count("BLUE") == 0
    _consider(queue, tick=1200, seq=0)
    _consider(queue, tick=1250, seq=1)
    assert queue.pending_count("BLUE") == 2
    assert queue.pending_count("RED") == 0


# ---------- 예비대 `reserve_commit` 승인 우회 (#26, N-29) ----------


def _reserve_queue(*, policy: str = "A-2") -> ApprovalQueue:
    """`reserve_commit`만 켠 큐 — 다른 트리거(제한 구역 화력)가 섞이지 않게 한다."""
    spec = ApprovalSpec(
        enabled=True,
        policy=policy,  # type: ignore[arg-type]
        triggers=("reserve_commit",),
        reserve_units=(BLUE_UNIT,),
    )
    return ApprovalQueue(spec, match_id="m-s7-reserve")


def _reserve_payload() -> dict[str, Any]:
    """예비대 한 부대의 이동 하나 — 이 항이 붙잡히면 엔진에 한 발도 닿지 않는다."""
    return _envelope(actions=[{"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 6, "y": 10}}])


def test_reserve_commit_is_reheld_while_the_first_submission_is_pending() -> None:
    queue = _reserve_queue()
    first = _consider(queue, payload=_reserve_payload(), tick=1200, seq=0)
    assert first.admitted == ()
    assert first.held[0].triggers == ("reserve_commit",)
    # 보류 중에 같은 부대를 다시 참조해도 승인 없이 통과하지 않는다(#26 재현 1).
    second = _consider(queue, payload=_reserve_payload(), tick=1250, seq=1)
    assert second.admitted == ()
    assert [item.triggers for item in second.held] == [("reserve_commit",)]
    assert queue.pending_count("BLUE") == 2


def test_reserve_commit_is_reheld_after_the_operator_rejects() -> None:
    queue = _reserve_queue()
    first = _consider(queue, payload=_reserve_payload(), tick=1200, seq=0)
    assert first.held[0].triggers == ("reserve_commit",)
    queue.resolve(
        side="BLUE",
        coa_id=coa_id_for(1200, 0),
        action="reject",
        tick=1210,
        reject_reason="roe_violation",
    )
    assert queue.pending_count("BLUE") == 0
    # 기각은 집행이 아니다 — 다음 지휘 주기도 다시 물어야 한다(#26 재현 2).
    second = _consider(queue, payload=_reserve_payload(), tick=1250, seq=1)
    assert second.admitted == ()
    assert [item.triggers for item in second.held] == [("reserve_commit",)]


def test_reserve_commit_is_reheld_after_the_hold_expires() -> None:
    queue = _reserve_queue()
    _consider(queue, payload=_reserve_payload(), tick=1200, seq=0)
    assert [item.coa_id for item in queue.expire(1260)] == [coa_id_for(1200, 0)]
    # 만료도 집행이 아니다(#26 재현 3).
    second = _consider(queue, payload=_reserve_payload(), tick=1300, seq=1)
    assert second.admitted == ()
    assert [item.triggers for item in second.held] == [("reserve_commit",)]


def test_reserve_commit_after_approval_and_drain_stops_holding() -> None:
    """승인 → `drain` 집행이 끝나면 그 부대는 투입된 것이다 — 다음 COA는 묻지 않는다."""
    queue = _reserve_queue()
    _consider(queue, payload=_reserve_payload(), tick=1200, seq=0)
    queue.resolve(side="BLUE", coa_id=coa_id_for(1200, 0), action="approve", tick=1210)
    assert [order.kind for order in queue.drain(1210)] == ["move"]
    later = _consider(queue, payload=_reserve_payload(), tick=1250, seq=1)
    assert [order.kind for order in later.admitted] == ["move"]
    assert later.held == ()


def _reserve_queue_for(unit_id: str) -> ApprovalQueue:
    spec = ApprovalSpec(
        enabled=True,
        policy="A-2",
        triggers=("reserve_commit",),
        reserve_units=(unit_id,),
    )
    return ApprovalQueue(spec, match_id="m-s7-reserve")


@pytest.mark.parametrize(
    ("action", "reserve_unit", "kind"),
    [
        (
            {"kind": "support_fire", "battery_id": BLUE_ART, "target": {"x": 9, "y": 7}},
            BLUE_ART,
            "support_fire",
        ),
        (
            {"kind": "resupply", "supplier_id": BLUE_SUP, "receiver_id": BLUE_UNIT},
            BLUE_SUP,
            "resupply",
        ),
    ],
)
def test_reserve_commit_uses_the_order_target_unit_after_drain(
    action: dict[str, Any], reserve_unit: str, kind: str
) -> None:
    """포격(`battery_id`)·보급(`supplier_id`) 예비대도 승인·집행 후 확정된다(#37)."""
    queue = _reserve_queue_for(reserve_unit)
    payload = _envelope(actions=[action])
    first = _consider(queue, payload=payload, tick=1200, seq=0)
    assert first.admitted == ()
    assert [item.triggers for item in first.held] == [("reserve_commit",)]
    queue.resolve(side="BLUE", coa_id=coa_id_for(1200, 0), action="approve", tick=1210)
    assert [order.kind for order in queue.drain(1210)] == [kind]
    later = _consider(queue, payload=payload, tick=1250, seq=1)
    assert [order.kind for order in later.admitted] == [kind]
    assert later.held == ()
