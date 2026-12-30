"""리플렉터 단위 테스트 — 분류 17종·제안 17종·상한 `None`·진영 격리·결정론 (설계 §10, P4-7).

합성 트레이스는 **아티팩트 행 모양 그대로** 만든다(`credit.{SIDE}.jsonl`·`routing.jsonl`·
`coa.{SIDE}.jsonl`·`operator.jsonl`·`orders.{SIDE}.jsonl`·`events.{SIDE}.jsonl`). 그래야 분류기가
실제 파일에서 도는 것과 같은 경로를 테스트한다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import pytest

from commandgrid.evals.opeval.reflector import (
    FAILURE_CLASSES,
    OPERATORS,
    BundleContext,
    IsolationError,
    MemoryTraceSource,
    RunTraceSource,
    SideTrace,
    diagnose,
    load_side_trace,
    propose,
    reflect,
)

BLUE = "BLUE"
MATCH = "m-reflector-test"


# ---------------------------------------------------------------------------
# 행 공장 — 아티팩트 스키마의 최소 부분집합
# ---------------------------------------------------------------------------


def credit(
    seq: int,
    *,
    tick: int = 600,
    status: str = "OK",
    issued: int = 4,
    accepted: int = 4,
    reasons: Mapping[str, int] | None = None,
    credit_milli: int = 0,
    tier: str = "fast",
    late: int = 0,
    truncated: bool = False,
    side: str = BLUE,
) -> dict[str, Any]:
    return {
        "match_id": MATCH,
        "side": side,
        "seat_id": f"{side}:TOC-C2",
        "role": "COMMANDER",
        "decision_seq": seq,
        "tick": tick,
        "tier": tier,
        "status": status,
        "issued": issued,
        "accepted": accepted,
        "rejected_by_reason": dict(reasons or {}),
        "order_ids": [],
        "fallback": False,
        "prompt_tokens": 1_800,
        "prompt_trims": [],
        "prompt_over_cap": False,
        "tokens_in": 0,
        "tokens_out": 0,
        "cost_usd_micro": 0,
        "credit_milli": credit_milli,
        "credit_milli_short": credit_milli,
        "credit_milli_long": credit_milli,
        "late": late,
        "deadline_margin_ms": 500,
        "approval_required": False,
        "approval_held": 0,
        "truncated_short": truncated,
        "truncated_long": truncated,
    }


def routing(
    seq: int,
    *,
    tick: int = 600,
    tier: str = "fast",
    latency: int = 120,
    prior: int = 300,
    accepted: int = 4,
    dropped: int = 0,
    reason: str = "fast_prior_fits",
    margin: int = 800,
    trims: Sequence[str] = (),
    side: str = BLUE,
) -> dict[str, Any]:
    return {
        "match_id": MATCH,
        "tick": tick,
        "side": side,
        "seat_id": f"{side}:TOC-C2",
        "decision_seq": seq,
        "chosen_tier": tier,
        "reason": reason,
        "deadline_margin_ms": margin,
        "adapter_latency_ms": latency,
        "prior_p95_ms": prior,
        "accepted": accepted,
        "dropped": dropped,
        "outcome": "OK",
        "prompt_budget": {"estimated_tokens": 1_800, "trims": list(trims), "over_cap": False},
    }


def coa(
    seq: int,
    *,
    coa_id: str | None = None,
    tick: int = 600,
    priorities: Sequence[str] = ("obj:OBJ-1",),
    rationale: Sequence[Mapping[str, Any]] | None = None,
    dropped: Sequence[str] = (),
    actions: Sequence[str] = ("move",),
    side: str = BLUE,
) -> dict[str, Any]:
    body = (
        [{"id": "r1", "kind": "obj", "ref": "obj:OBJ-1", "claim": ""}]
        if rationale is None
        else list(rationale)
    )
    return {
        "match_id": MATCH,
        "coa_id": coa_id or f"coa-{tick:06d}-{seq + 1:02d}",
        "side": side,
        "seat_id": f"{side}:TOC-C2",
        "decision_seq": seq,
        "tick": tick,
        "intent": {"statement": "hold", "revision": 0, "priorities": list(priorities)},
        "actions": [
            {"kind": kind, "unit_id": "BLU-INF-101", "order_id": f"ord-{tick:06d}-01"}
            for kind in actions
        ],
        "rationale": body,
        "risk": {"level": "low", "drivers": [], "note": ""},
        "approval": {"required": False, "reasons": []},
        "verdict": {
            "problems": [],
            "dropped_rationale": list(dropped),
            "dropped_actions": 0,
            "trimmed": 0,
            "forced": [],
            "coverage_milli": 900,
            "approval_held": 0,
            "executed": len(actions),
        },
    }


def order(
    seq: int,
    *,
    kind: str = "move",
    unit: str = "BLU-INF-101",
    tick: int = 600,
    reason: str = "ACCEPT",
    status: str = "ACCEPT",
    detail: str = "",
    side: str = BLUE,
) -> dict[str, Any]:
    return {
        "tick": tick,
        "status": status,
        "reason": reason,
        "detail": detail,
        "source": "agent",
        "reidentified": False,
        "decision_side": side,
        "decision_seq": seq,
        "order": {
            "order_id": f"ord-{tick:06d}-{seq % 900 + 1:03d}",
            "kind": kind,
            "unit_id": unit,
        },
    }


def event(kind: str, tick: int, *, side: str = BLUE, summary: str = "") -> dict[str, Any]:
    return {
        "event_id": f"evt-{tick:06d}-0001",
        "tick": tick,
        "kind": kind,
        "side": side,
        "sector": None,
        "summary": summary,
        "magnitude": 0,
    }


def operator(
    seq: int,
    *,
    tick: int = 900,
    kind: str = "held",
    coa_id: str = "",
    index: int = 0,
    reason: str | None = None,
    latency: int | None = None,
    side: str = BLUE,
) -> dict[str, Any]:
    return {
        "match_id": MATCH,
        "seq": seq,
        "tick": tick,
        "event": kind,
        "side": side,
        "seat_id": f"{side}:TOC-C2",
        "coa_id": coa_id,
        "action_index": index,
        "kind": "",
        "order_id": "",
        "triggers": [],
        "policy": "A-2",
        "source": "operator",
        "reject_reason": reason,
        "held_tick": tick if kind == "held" else 800,
        "expires_tick": None,
        "latency_ticks": latency,
    }


def trace(
    *,
    credit_rows: Sequence[Mapping[str, Any]] = (),
    routing_rows: Sequence[Mapping[str, Any]] = (),
    coa_rows: Sequence[Mapping[str, Any]] = (),
    order_rows: Sequence[Mapping[str, Any]] = (),
    event_rows: Sequence[Mapping[str, Any]] = (),
    operator_rows: Sequence[Mapping[str, Any]] = (),
    cadence_ticks: int = 50,
    seeds: Sequence[int] = (7, 8),
) -> SideTrace:
    return SideTrace(
        match_id=MATCH,
        side=BLUE,
        credit=tuple(credit_rows),
        coa=tuple(coa_rows),
        orders=tuple(order_rows),
        events=tuple(event_rows),
        routing=tuple(routing_rows),
        operator=tuple(operator_rows),
        cadence_ticks=cadence_ticks,
        seeds=tuple(seeds),
    )


def _classes(sample: SideTrace) -> tuple[str, ...]:
    return tuple(finding.failure_class for finding in diagnose(sample))


def _operators(sample: SideTrace, context: BundleContext | None = None) -> set[str]:
    findings = diagnose(sample)
    proposals = propose(sample, findings, context or BundleContext())
    return {str(row["operator"]).split(".")[0] for row in proposals}


# ---------------------------------------------------------------------------
# 픽스처 — 분류 1건씩
# ---------------------------------------------------------------------------


def clean_trace() -> SideTrace:
    """정상 트레이스 — 어떤 분류도 걸리지 않아야 한다(오탐 0)."""
    rows = [credit(seq, credit_milli=40) for seq in range(10)]
    routes = [routing(seq) for seq in range(10)]
    coas = [coa(seq) for seq in range(5)]
    orders = [order(seq) for seq in range(5)]
    return trace(credit_rows=rows, routing_rows=routes, coa_rows=coas, order_rows=orders)


def timeout_deadline_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(6)]
    rows += [credit(seq, status="TIMEOUT", issued=0, accepted=0) for seq in range(6, 10)]
    routes = [routing(seq, margin=-120) for seq in range(10)]
    return trace(credit_rows=rows, routing_rows=routes)


def timeout_adapter_trace() -> SideTrace:
    rows = [credit(seq, status="ERROR", issued=0, accepted=0) for seq in range(3)]
    rows.append(credit(9, tier="deep"))
    routes = [routing(seq) for seq in range(4)]
    return trace(credit_rows=rows, routing_rows=routes)


def schema_drop_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(10)]
    routes = [routing(seq, accepted=9, dropped=1) for seq in range(10)]
    return trace(credit_rows=rows, routing_rows=routes)


def reject_trace(
    reason: str, *, count: int = 6, credit_milli: int = -200, kind: str = "support_fire"
) -> SideTrace:
    rows = [credit(seq, reasons={reason: 1}, credit_milli=credit_milli) for seq in range(count)]
    orders = [order(seq, kind=kind, reason=reason, status="REJECT") for seq in range(count)]
    routes = [routing(seq) for seq in range(count)]
    return trace(credit_rows=rows, routing_rows=routes, order_rows=orders)


def idle_trace() -> SideTrace:
    rows = [credit(seq, issued=0, accepted=0) for seq in range(2)]
    rows += [credit(seq, issued=4) for seq in range(2, 10)]
    routes = [routing(seq) for seq in range(10)]
    return trace(credit_rows=rows, routing_rows=routes)


def intent_drift_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(6)]
    coas = [coa(seq) for seq in range(3)]
    coas += [coa(seq, priorities=(), rationale=[]) for seq in range(3, 6)]
    return trace(credit_rows=rows, coa_rows=coas)


def msr_neglect_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(6)]
    events = [event("MSR_INTERDICTED", 200), event("MSR_RESTORED", 900)]
    orders = [order(seq, kind="resupply", unit="BLU-SUP-101") for seq in range(3)]
    return trace(credit_rows=rows, event_rows=events, order_rows=orders)


def air_waste_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(6)]
    events = [event("SORTIE_LOST", 900), event("SORTIE_LOST", 910), event("SORTIE_LOST", 920)]
    orders = [order(0, kind="sortie", unit="BLU-AIR-001", tick=850)]
    return trace(credit_rows=rows, event_rows=events, order_rows=orders)


def tier_mismatch_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(8)]
    routes = [routing(seq, latency=600, prior=300) for seq in range(8)]
    return trace(credit_rows=rows, routing_rows=routes)


def credit_cluster_trace() -> SideTrace:
    """FIRES 절 8건이 크게 음수, INTENT 절 60건이 중립 — 전체 평균 - 2 sigma 아래."""
    fires = [credit(seq, credit_milli=-900) for seq in range(8)]
    neutral = [credit(seq, credit_milli=100) for seq in range(8, 68)]
    orders = [order(seq, kind="support_fire") for seq in range(8)]
    orders += [order(seq, kind="move") for seq in range(8, 68)]
    return trace(credit_rows=fires + neutral, order_rows=orders)


def operator_reject_repeat_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(5)]
    coas = [coa(seq, actions=("support_fire",)) for seq in range(5)]
    rejects = [
        operator(
            seq, tick=900 + seq, kind="rejected", coa_id=coas[seq]["coa_id"], reason="bad_intel"
        )
        for seq in range(5)
    ]
    return trace(credit_rows=rows, coa_rows=coas, operator_rows=rejects)


def approval_stale_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(5)]
    coas = [coa(seq, actions=("sortie",)) for seq in range(3)]
    rows_ops = [
        operator(seq, tick=800 + seq, kind="held", coa_id=coas[0]["coa_id"]) for seq in range(5)
    ]
    rows_ops += [
        operator(10 + seq, tick=900 + seq, kind="expired", coa_id=coas[0]["coa_id"], latency=180)
        for seq in range(2)
    ]
    return trace(credit_rows=rows, coa_rows=coas, operator_rows=rows_ops)


def rationale_unverified_trace() -> SideTrace:
    rows = [credit(seq) for seq in range(4)]
    coas = [coa(seq, rationale=[], dropped=["rat:missing-1"]) for seq in range(4)]
    return trace(credit_rows=rows, coa_rows=coas)


#: 분류 → 픽스처. `test_each_failure_class_has_one_fixture`가 17종 전부를 돈다.
FIXTURES: Mapping[str, Any] = {
    "timeout_deadline": timeout_deadline_trace,
    "timeout_adapter": timeout_adapter_trace,
    "schema_drop": schema_drop_trace,
    "reject_out_of_range": lambda: reject_trace("OUT_OF_RANGE"),
    "reject_wrong_platform": lambda: reject_trace("WRONG_PLATFORM"),
    "reject_comm_severed": lambda: reject_trace("COMMS_SEVERED"),
    "human_lock_clash": lambda: reject_trace("HUMAN_LOCK"),
    "duplicate_fire": lambda: reject_trace("DUPLICATE"),
    "idle_no_orders": idle_trace,
    "intent_drift": intent_drift_trace,
    "msr_neglect": msr_neglect_trace,
    "air_waste": air_waste_trace,
    "tier_mismatch": tier_mismatch_trace,
    "credit_negative_cluster": credit_cluster_trace,
    "operator_reject_repeat": operator_reject_repeat_trace,
    "approval_stale": approval_stale_trace,
    "rationale_unverified": rationale_unverified_trace,
}


# ---------------------------------------------------------------------------
# 분류 — 17종
# ---------------------------------------------------------------------------


def test_reflector_declares_seventeen_failure_classes() -> None:
    assert len(FAILURE_CLASSES) == 17
    assert len(set(FAILURE_CLASSES)) == 17
    #: 브리프의 "16종"은 표 개정 전 숫자다 — 표(설계 §10.3) 전 행이 구현되었는지 센다.
    assert "approval_stale" in FAILURE_CLASSES
    assert "rationale_unverified" in FAILURE_CLASSES
    assert "credit_negative_cluster" in FAILURE_CLASSES


def test_clean_trace_reports_no_findings() -> None:
    assert diagnose(clean_trace()) == ()


@pytest.mark.parametrize("failure_class", sorted(FIXTURES))
def test_each_failure_class_has_one_fixture(failure_class: str) -> None:
    """합성 트레이스 하나가 그 분류를 1건 이상 낸다(P4-7 수용 기준)."""
    sample = FIXTURES[failure_class]()
    found = _classes(sample)
    assert failure_class in found, found
    finding = next(item for item in diagnose(sample) if item.failure_class == failure_class)
    assert finding.samples >= 0
    assert finding.rule
    assert finding.denominator >= 0


def test_failure_class_fixtures_cover_all_declared_classes() -> None:
    assert set(FIXTURES) == set(FAILURE_CLASSES)


def test_timeout_deadline_needs_both_ratio_and_negative_margin() -> None:
    """비율만 높고 여유가 양수면 `timeout_deadline`이 아니다 — 두 조건을 함께 본다."""
    rows = [credit(seq, status="TIMEOUT", issued=0, accepted=0) for seq in range(4)]
    rows += [credit(seq) for seq in range(4, 10)]
    sample = trace(credit_rows=rows, routing_rows=[routing(seq, margin=200) for seq in range(10)])
    assert "timeout_deadline" not in _classes(sample)


def test_reject_class_requires_top_reason() -> None:
    """최다 사유가 아니면 분류하지 않는다(§10.3 "상위")."""
    rows = [credit(seq, reasons={"OUT_OF_RANGE": 1, "DUPLICATE": 5}) for seq in range(6)]
    sample = trace(credit_rows=rows, routing_rows=[routing(seq) for seq in range(6)])
    found = _classes(sample)
    assert "duplicate_fire" in found
    assert "reject_out_of_range" not in found


def test_reject_below_three_rows_is_noise() -> None:
    rows = [credit(0, reasons={"OUT_OF_RANGE": 1}), credit(1), credit(2)]
    sample = trace(credit_rows=rows, routing_rows=[routing(seq) for seq in range(3)])
    assert "reject_out_of_range" not in _classes(sample)


def test_intent_drift_excludes_comms_severed_window() -> None:
    """통신 두절 구간의 COA는 '의도 미기재' 판정에서 뺀다(§10.3)."""
    rows = [credit(seq) for seq in range(6)]
    coas = [coa(seq, tick=100 + seq, priorities=(), rationale=[]) for seq in range(4)]
    events = [event("COMMS_SEVERED", 0), event("COMMS_RESTORED", 400)]
    sample = trace(credit_rows=rows, coa_rows=coas, event_rows=events)
    assert "intent_drift" not in _classes(sample)


def test_credit_cluster_ignores_warmup_rows() -> None:
    """`tick < 300` 결정은 집계에서 빠진다(§9.3 워밍업)."""
    fires = [credit(seq, tick=100, credit_milli=-1000) for seq in range(8)]
    neutral = [credit(seq, credit_milli=100) for seq in range(8, 68)]
    orders = [order(seq, kind="support_fire", tick=100) for seq in range(8)]
    orders += [order(seq, kind="move") for seq in range(8, 68)]
    sample = trace(credit_rows=fires + neutral, order_rows=orders)
    assert "credit_negative_cluster" not in _classes(sample)


def test_approval_stale_from_expiry_rate() -> None:
    finding = next(
        item for item in diagnose(approval_stale_trace()) if item.failure_class == "approval_stale"
    )
    #: 만료 2 / 보류 5 = 400‰ ≥ 200‰.
    assert finding.measure >= 200
    assert finding.decisions == (0,)


def test_operator_reject_repeat_points_at_the_section() -> None:
    finding = next(
        item
        for item in diagnose(operator_reject_repeat_trace())
        if item.failure_class == "operator_reject_repeat"
    )
    assert finding.section == "FIRES"
    assert finding.samples == 5


def test_rationale_unverified_counts_dropped_over_total() -> None:
    finding = next(
        item
        for item in diagnose(rationale_unverified_trace())
        if item.failure_class == "rationale_unverified"
    )
    assert finding.measure == 1_000
    assert finding.denominator == 4


def test_findings_rank_evidence_by_credit() -> None:
    """근거는 **신용 하위**가 먼저다(§9.7). 같은 분류면 결정 번호로 고정한다."""
    rows = [
        credit(0, reasons={"OUT_OF_RANGE": 1}, credit_milli=-100),
        credit(1, reasons={"OUT_OF_RANGE": 1}, credit_milli=-500),
        credit(2, reasons={"OUT_OF_RANGE": 1}, credit_milli=-300),
    ]
    sample = trace(credit_rows=rows, routing_rows=[routing(seq) for seq in range(3)])
    reflection = reflect(sample)
    proposal = next(
        row for row in reflection.proposals if row["operator"] == "M-5.range_check_first"
    )
    decisions = proposal["evidence"]["decisions"]
    assert [item["decision_seq"] for item in decisions] == [1, 2, 0]
    assert proposal["evidence"]["mean_credit_milli"] == -300


# ---------------------------------------------------------------------------
# 제안 — 17종 · 상한
# ---------------------------------------------------------------------------


def test_reflector_declares_seventeen_operators() -> None:
    assert len(OPERATORS) == 17
    assert len(set(OPERATORS)) == 17


@pytest.mark.parametrize(
    ("operator", "sample_factory", "context"),
    [
        ("M-1", timeout_adapter_trace, BundleContext(tiers=("fast",))),
        ("M-2", timeout_deadline_trace, BundleContext()),
        ("M-3", schema_drop_trace, BundleContext(max_output_tokens=800)),
        (
            "M-4",
            lambda: trace(
                credit_rows=[credit(seq) for seq in range(6)],
                routing_rows=[routing(seq, reason="deep_urgency", tier="deep") for seq in range(6)],
            ),
            BundleContext(),
        ),
        #: 신용이 양수면 R-1(근거 필요)이 서지 않으므로 M-5가 단독으로 선다.
        ("M-5", lambda: reject_trace("OUT_OF_RANGE", credit_milli=120), BundleContext()),
        ("M-6", intent_drift_trace, BundleContext()),
        ("M-7", msr_neglect_trace, BundleContext()),
        ("M-8", air_waste_trace, BundleContext()),
        (
            "M-9",
            lambda: trace(
                credit_rows=[credit(seq, late=1, credit_milli=-400) for seq in range(5)]
                + [credit(seq, credit_milli=100) for seq in range(5, 10)],
            ),
            BundleContext(cadence_ticks=50),
        ),
        (
            "M-10",
            lambda: trace(
                credit_rows=[credit(seq, issued=0, accepted=0) for seq in range(2)]
                + [credit(seq) for seq in range(2, 10)],
                routing_rows=[routing(seq, dropped=1) for seq in range(10)],
            ),
            BundleContext(max_orders=8),
        ),
        ("M-11", approval_stale_trace, BundleContext(approval_policy="A-2")),
        ("R-1", lambda: reject_trace("OUT_OF_RANGE"), BundleContext()),
        ("R-2", tier_mismatch_trace, BundleContext(prior_p95_ms={"fast": 300})),
        ("R-3", schema_drop_trace, BundleContext(schema_retry_used=False)),
        (
            "R-4",
            clean_trace,
            BundleContext(
                memory_lines=(
                    "Keep the MSR open before pushing inland. " * 6,
                    "Never fire support_fire beyond eight sectors. " * 6,
                ),
                sections={
                    "system": 676,
                    "scenario": 45,
                    "ontology": 163,
                    "playbook": 120,
                    "memory": 0,
                    "snapshot": 0,
                },
            ),
        ),
        (
            "R-5",
            lambda: trace(
                credit_rows=[credit(seq) for seq in range(10)],
                routing_rows=[routing(seq, trims=("L2.contacts_12",)) for seq in range(10)],
            ),
            BundleContext(),
        ),
        ("R-6", rationale_unverified_trace, BundleContext()),
    ],
)
def test_each_operator_can_be_proposed(
    operator: str, sample_factory: Any, context: BundleContext
) -> None:
    """연산 17종이 각각 전제를 만족하는 트레이스에서 제안된다(P4-7 수용 기준)."""
    assert operator in _operators(sample_factory(), context)


def test_proposal_operators_are_all_declared() -> None:
    produced: set[str] = set()
    for failure_class in FAILURE_CLASSES:
        produced |= _operators(FIXTURES[failure_class]())
    assert produced <= set(OPERATORS)


def test_proposal_ids_are_sequential_and_stable() -> None:
    reflection = reflect(reject_trace("OUT_OF_RANGE"))
    ids = [row["proposal_id"] for row in reflection.proposals]
    assert ids == [f"p-{index:04d}" for index in range(1, len(ids) + 1)]


def test_proposal_evidence_carries_seeds_and_order_count() -> None:
    reflection = reflect(reject_trace("OUT_OF_RANGE"))
    proposal = next(row for row in reflection.proposals if row["operator"] == "R-1.playbook_patch")
    assert proposal["evidence"]["seeds"] == [7, 8]
    assert proposal["evidence"]["of_orders"] == 6
    assert proposal["evidence"]["learnable"] is True


def test_playbook_patch_requires_negative_credit_evidence() -> None:
    """§10.4 R-1 전제: 표본 N≥5 **그리고** 신용 음수. 신용이 양수면 패치 제안이 없다."""
    sample = reject_trace("OUT_OF_RANGE", credit_milli=120)
    assert "R-1" not in _operators(sample)


def test_playbook_patch_rejected_when_section_is_full() -> None:
    """절이 상한(240)에 닿으면 문장을 더하지 않는다 — `None`."""
    sample = reject_trace("OUT_OF_RANGE")
    context = BundleContext(
        sections={
            "system": 676,
            "scenario": 45,
            "ontology": 163,
            "playbook": 240,
            "memory": 0,
            "snapshot": 0,
        }
    )
    operators = _operators(sample, context)
    assert "R-1" not in operators
    assert "M-5" not in operators


def test_playbook_patch_rejected_when_section_patch_count_is_full() -> None:
    sample = reject_trace("OUT_OF_RANGE")
    context = BundleContext(patches_applied={"FIRES": 2})
    assert "M-5" not in _operators(sample, context)


def test_generation_patch_cap_blocks_fourth_text_patch() -> None:
    """세대당 3패치(§10.4 R-1) — 네 번째 절 패치는 `None`이다."""
    sample = trace(
        credit_rows=[
            credit(seq, reasons={"OUT_OF_RANGE": 1}, credit_milli=-300) for seq in range(6)
        ],
        order_rows=[order(seq, kind="support_fire", tick=500) for seq in range(6)],
        coa_rows=[coa(seq, rationale=[], dropped=["rat:x"]) for seq in range(6)],
        event_rows=[
            event("MSR_INTERDICTED", 100),
            event("MSR_RESTORED", 900),
            event("SORTIE_LOST", 900),
            event("SORTIE_LOST", 910),
            event("SORTIE_LOST", 920),
        ],
    )
    findings = diagnose(sample)
    proposals = propose(sample, findings, BundleContext())
    text_patches = [
        row
        for row in proposals
        if isinstance(row.get("patch"), dict)
        and row["patch"].get("section") in {"FIRES", "SUPPLY", "INTENT", "AIR", "system"}
    ]
    assert len(text_patches) == 3
    #: 앞의 세 절(FIRES·SUPPLY·AIR)은 통과하고 네 번째(SYSTEM)가 상한에서 잘린다.
    assert [row["patch"]["section"] for row in text_patches] == ["FIRES", "SUPPLY", "AIR"]
    assert "R-6" not in {str(row["operator"]).split(".")[0] for row in proposals}


@pytest.mark.parametrize(
    ("operator", "sample_factory", "context"),
    [
        ("M-1", timeout_adapter_trace, BundleContext(tiers=("fast", "deep"))),
        ("M-2", timeout_deadline_trace, BundleContext(tier_timeout_ms={"fast": 2_000})),
        ("M-3", schema_drop_trace, BundleContext(max_output_tokens=250)),
        (
            "M-9",
            lambda: trace(credit_rows=[credit(seq, late=1, credit_milli=-400) for seq in range(6)]),
            BundleContext(cadence_ticks=30),
        ),
        ("M-10", idle_trace, BundleContext(max_orders=12)),
        ("M-11", approval_stale_trace, BundleContext(approval_policy="A-1")),
        ("R-2", tier_mismatch_trace, BundleContext(prior_recalibrated=True)),
        ("R-3", schema_drop_trace, BundleContext(schema_retry_used=True)),
        ("R-4", clean_trace, BundleContext(memory_lines=("short lesson",))),
    ],
)
def test_operator_returns_none_at_parameter_bounds(
    operator: str, sample_factory: Any, context: BundleContext
) -> None:
    """파라미터 허용 범위를 넘으면 그 연산은 제안을 만들지 않는다(`None`)."""
    findings = diagnose(sample_factory())
    proposals = propose(sample_factory(), findings, context)
    assert operator not in {str(row["operator"]).split(".")[0] for row in proposals}


def test_rationale_discipline_respects_system_cap() -> None:
    """SYSTEM이 상한(750)에 닿으면 문장 교체도 `None` — 상한을 올려 예산을 만들지 않는다."""
    sample = rationale_unverified_trace()
    context = BundleContext(
        sections={
            "system": 750,
            "scenario": 45,
            "ontology": 163,
            "playbook": 120,
            "memory": 0,
            "snapshot": 0,
        }
    )
    assert "R-6" not in _operators(sample, context)


def test_prompt_budget_is_never_exceeded_by_proposals() -> None:
    """어떤 제안도 총합 2,200을 넘기지 않는다(§7.1·N-26)."""
    for failure_class in FAILURE_CLASSES:
        reflection = reflect(FIXTURES[failure_class]())
        for row in reflection.proposals:
            caps = row["caps_check"]
            if "total_tokens_after" in caps:
                assert caps["total_tokens_after"] <= caps["total_cap"] == 2_200


# ---------------------------------------------------------------------------
# 진영 격리 (I-6)
# ---------------------------------------------------------------------------


def test_memory_source_refuses_other_side_projection() -> None:
    source = MemoryTraceSource({}, BLUE)
    with pytest.raises(IsolationError):
        source.read_jsonl("credit.RED.jsonl")


def test_memory_source_refuses_whole_match_orders_file() -> None:
    source = MemoryTraceSource({}, BLUE)
    with pytest.raises(IsolationError):
        source.read_jsonl("orders.jsonl")


def test_run_trace_source_refuses_forbidden_files(tmp_path: Any) -> None:
    (tmp_path / "orders.jsonl").write_text("{}\n", encoding="utf-8")
    source = RunTraceSource(tmp_path, BLUE)
    with pytest.raises(IsolationError):
        source.read_jsonl("orders.jsonl")
    with pytest.raises(IsolationError):
        source.read_jsonl("metrics.json")


def test_loader_reads_only_own_side_names() -> None:
    source = MemoryTraceSource({}, BLUE)
    load_side_trace(source, BLUE)
    requested = source.requested
    assert requested
    assert all("RED" not in name for name in requested)
    assert "orders.jsonl" not in requested
    assert "events.jsonl" not in requested


def test_loader_filters_shared_files_by_side() -> None:
    rows: dict[str, Sequence[Mapping[str, Any]]] = {
        "routing.jsonl": [
            routing(0, side="BLUE"),
            routing(1, side="RED"),
        ],
        "operator.jsonl": [
            operator(0, side="RED", kind="rejected", reason="bad_intel", coa_id="coa-x"),
        ],
        "credit.BLUE.jsonl": [credit(0)],
    }
    sample = load_side_trace(MemoryTraceSource(rows, BLUE), BLUE)
    assert len(sample.routing) == 1
    assert sample.routing[0]["side"] == "BLUE"
    assert sample.operator == ()


def test_empty_trace_yields_empty_reflection() -> None:
    reflection = reflect(trace())
    assert reflection.findings == ()
    assert reflection.proposals == ()


def test_run_trace_source_reads_only_its_own_projection(tmp_path: Any) -> None:
    import json

    (tmp_path / "credit.BLUE.jsonl").write_text(json.dumps(credit(0)) + "\n", encoding="utf-8")
    (tmp_path / "orders.jsonl").write_text(json.dumps(order(0)) + "\n", encoding="utf-8")
    source = RunTraceSource(tmp_path, BLUE)
    sample = load_side_trace(source, BLUE)
    assert len(sample.credit) == 1
    assert sample.orders == ()
    assert "orders.jsonl" not in source.requested


def test_loader_sorts_rows_for_determinism() -> None:
    rows = {
        "credit.BLUE.jsonl": [credit(3), credit(1), credit(2)],
        "coa.BLUE.jsonl": [coa(2, tick=800), coa(1, tick=400)],
    }
    sample = load_side_trace(MemoryTraceSource(rows, BLUE), BLUE)
    assert [row["decision_seq"] for row in sample.credit] == [1, 2, 3]
    assert [row["decision_seq"] for row in sample.coa] == [1, 2]


# ---------------------------------------------------------------------------
# 결정론
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("failure_class", sorted(FIXTURES))
def test_reflection_is_deterministic(failure_class: str) -> None:
    """같은 입력 두 번 → 같은 분류·같은 제안·같은 다이제스트."""
    first = reflect(FIXTURES[failure_class]())
    second = reflect(FIXTURES[failure_class]())
    assert first.digest() == second.digest()
    assert first.jsonl() == second.jsonl()


def test_reflection_summary_matches_proposals() -> None:
    reflection = reflect(reject_trace("OUT_OF_RANGE"))
    summary = reflection.summary()
    assert summary["proposals"] == len(reflection.proposals)
    assert summary["match_id"] == MATCH
    assert summary["side"] == BLUE
    assert summary["failure_classes"]["reject_out_of_range"] == 1
    assert "reject_out_of_range" in summary["learnable"]


def test_proposal_jsonl_is_sorted_json() -> None:
    reflection = reflect(reject_trace("OUT_OF_RANGE"))
    text = reflection.jsonl()
    assert text.endswith("\n")
    first = text.splitlines()[0]
    assert first.startswith("{") and '"proposal_id"' in first


def test_r2_caps_the_prior_at_the_feasible_margin() -> None:
    """측정 p95가 데드라인을 넘으면 여유를 남기는 상한으로 자른다(#20, 설계 §13.1 O-2)."""
    sample = trace(
        credit_rows=[credit(seq) for seq in range(8)],
        routing_rows=[routing(seq, latency=1_900, prior=300) for seq in range(8)],
    )
    context = BundleContext(
        prior_p95_ms={"fast": 300},
        seat_deadline_ms=2_000,
        safety_ms=250,
        min_margin_ms=150,
    )
    proposals = propose(sample, diagnose(sample), context)
    r2 = next(row for row in proposals if str(row["operator"]).startswith("R-2"))
    value = r2["patch"]["value"]
    assert value == 2_000 - 250 - 150
    assert context.seat_deadline_ms - value - context.safety_ms >= context.min_margin_ms
    assert r2["caps_check"]["measured"] == 1_900


def test_m4_only_shifts_deep_urgency_up_by_one() -> None:
    """M-4는 `deep_urgency` +1만 제안한다 — 감소 분기·`min_margin_ms` 변경은 없다(#25)."""
    sample = trace(
        credit_rows=[credit(seq) for seq in range(6)],
        routing_rows=[routing(seq, reason="deep_urgency", tier="deep") for seq in range(6)],
    )
    proposals = propose(sample, diagnose(sample), BundleContext(deep_urgency=3, min_margin_ms=150))
    m4 = [row for row in proposals if str(row["operator"]).startswith("M-4.")]
    assert len(m4) == 1
    assert m4[0]["patch"] == {
        "target": "bundle.toml",
        "section": "routing",
        "op": "shift",
        "key": "deep_urgency",
        "value": 4,
    }
    for context in (BundleContext(deep_urgency=10), BundleContext(shifts_used={"deep_urgency": 1})):
        capped = propose(sample, diagnose(sample), context)
        assert all(not str(row["operator"]).startswith("M-4.") for row in capped)
