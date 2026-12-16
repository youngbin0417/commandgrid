"""단위: COA 봉투 — 스키마·근거 참조 무결성·ROE 트리거 강제·상한 (설계 §4.3·§4.4, N-28, P4-6).

이 파일이 고정하는 것

- **근거는 참조다**(N-28). COP·baked에 없는 참조는 **그 근거만** 버려지고 세어진다. 명령은 산다.
- **승인은 내릴 수 없다.** 고영향 트리거는 하네스가 강제한다 — 에이전트가 빼먹어도 걸린다.
- **배열 응답도 받는다**(§4.12). 없는 근거를 지어내지 않고 `coverage=0`으로 남긴다.
"""

from __future__ import annotations

from typing import Any

import pytest

from commandgrid.agents.league import coa as coa_module
from commandgrid.agents.league.coa import (
    Coa,
    CoaAction,
    coa_triggers,
    from_orders,
    parse,
    triggers_by_action,
    validate,
)
from commandgrid.core.snapshot import FogOfWarSnapshot, build_snapshot
from commandgrid.harness.seat import C2_MAX_ORDERS, C2_ORDERS
from commandgrid.scenarios import build_beachhead_scenario

BLUE_UNIT = "BLU-INF-101"
BLUE_ART = "BLU-ART-101"
BLUE_EW = "BLU-EW-101"
BLUE_FORMATION = "BLU-FMN-01"
OBJECTIVE = "OBJ-RG-02"
MSR = "msr-blue-lz"
TARGET_SECTOR = (9, 7)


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
        "intent": {
            "statement": "Hold OBJ-RG-02 with 1st Bn; fix enemy armor with fires",
            "revision": 12,
            "priorities": [f"obj:{OBJECTIVE}", f"msr:{MSR}", "preserve:armor"],
        },
        "actions": [
            {"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 6, "y": 10}, "ref": "r1"},
            {
                "kind": "support_fire",
                "battery_id": BLUE_ART,
                "target": {"x": 9, "y": 7},
                "rounds": 4,
                "ref": "r2",
            },
        ],
        "rationale": [
            {"id": "r1", "kind": "obj", "ref": OBJECTIVE, "claim": "reoccupy the ridge line"},
            {"id": "r2", "kind": "contact", "ref": "T-004", "claim": "armor track"},
        ],
        "risk": {"level": "moderate", "drivers": ["contact:T-004"], "note": "restricted zone"},
        "expected_moe": {"objective": 120, "preservation": -30},
        "confidence_milli": 640,
        "approval": {"required": False, "reasons": []},
    }
    payload.update(overrides)
    return payload


def _parse(
    payload: Any, *, snapshot: FogOfWarSnapshot | None = None
) -> tuple[Coa, tuple[str, ...]]:
    view = _snapshot() if snapshot is None else snapshot
    return parse(payload, snapshot=view, coa_id="coa-001200-01")


def _order_dicts(count: int, *, priority: int = 1) -> list[dict[str, Any]]:
    """같은 부대가 아닌 서로 다른 부대에 하나씩 — 중복 정리에 걸리지 않는 최소 명령 집합."""
    units = [
        "BLU-INF-101",
        "BLU-INF-102",
        "BLU-INF-103",
        "BLU-ARM-101",
        "BLU-REC-101",
        "BLU-SAM-101",
        "BLU-ENG-101",
        "BLU-SUP-101",
        "BLU-EW-101",
    ]
    rows: list[dict[str, Any]] = []
    for index in range(count):
        rows.append({"kind": "move", "unit_id": units[index % len(units)], "to": {"x": 5, "y": 9}})
    return rows


# ---------- 파싱 ----------


def test_parse_envelope_keeps_intent_rationale_and_risk() -> None:
    coa, problems = _parse(_envelope())
    assert problems == ()
    assert coa.coa_id == "coa-001200-01"
    assert coa.side == "BLUE"
    assert coa.seat_id == "BLUE:COMMANDER"
    assert coa.source == "envelope"
    assert coa.intent.revision == 12
    assert coa.intent.priorities == (f"obj:{OBJECTIVE}", f"msr:{MSR}", "preserve:armor")
    assert [action.kind for action in coa.actions] == ["move", "support_fire"]
    assert coa.actions[0].unit_id == BLUE_UNIT
    assert coa.actions[0].target == (6, 10)
    assert coa.actions[0].ref == "r1"
    assert coa.risk.level == "moderate"
    assert dict(coa.expected_moe) == {"objective": 120, "preservation": -30}
    assert coa.confidence_milli == 640


def test_parse_order_array_autofills_coa_id_and_leaves_rationale_empty() -> None:
    coa, problems = _parse([{"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 6, "y": 10}}])
    assert problems == ()
    assert coa.source == "orders"
    assert coa.coa_id == "coa-001200-01"
    assert len(coa.actions) == 1
    assert coa.actions[0].ref is None
    # 근거가 없는 응답은 근거가 없는 채로 남는다 — 지어내지 않는다.
    assert coa.rationale == ()
    verdict = validate(coa, snapshot=_snapshot(), baked=_snapshot().baked)
    assert verdict.coverage_milli == 0


def test_parse_order_array_accepts_orders_wrapper_key() -> None:
    coa, problems = _parse({"orders": [{"kind": "hold", "unit_id": BLUE_UNIT}]})
    assert problems == ()
    assert [action.kind for action in coa.actions] == ["hold"]


def test_parse_reports_schema_problems_without_dropping_the_whole_coa() -> None:
    payload = _envelope(
        actions=[
            {"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 6, "y": 10}},
            {"kind": "teleport", "unit_id": BLUE_UNIT},
        ],
        rationale=[{"id": "r1", "kind": "radar", "ref": OBJECTIVE}],
    )
    coa, problems = _parse(payload)
    assert len(coa.actions) == 1
    assert any("actions[1]" in problem for problem in problems)
    assert any("rationale[0]" in problem for problem in problems)
    assert coa.rationale == ()


def test_parse_caps_rationale_at_five_entries() -> None:
    payload = _envelope(
        rationale=[{"id": f"r{index}", "kind": "unit", "ref": BLUE_UNIT} for index in range(6)]
    )
    coa, problems = _parse(payload)
    assert len(coa.rationale) == coa_module.MAX_RATIONALE
    assert any("max_rationale" in problem for problem in problems)


# ---------- 근거 참조 (N-28) ----------


def test_validate_drops_missing_reference_but_keeps_the_order() -> None:
    snapshot = _snapshot()
    coa, _ = _parse(_envelope(), snapshot=snapshot)
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked)
    # `T-004`는 이 틱의 접촉 기억에 없다 — 그 근거만 버려지고 포격 명령은 남는다.
    assert "contact:T-004" in verdict.dropped_rationale
    assert verdict.coverage_milli == 500
    assert [action.kind for action in verdict.coa.actions] == ["move", "support_fire"]
    # 버려진 근거를 가리키던 `ref`도 함께 사라진다(없는 근거로 판단을 꾸미지 않는다).
    assert verdict.coa.actions[1].ref is None
    assert verdict.coa.actions[0].ref == "r1"


def test_validate_counts_each_reference_kind_against_the_cop() -> None:
    snapshot = _snapshot()
    payload = _envelope(
        rationale=[
            {"id": "r1", "kind": "unit", "ref": BLUE_UNIT},
            {"id": "r2", "kind": "obj", "ref": OBJECTIVE},
            {"id": "r3", "kind": "msr", "ref": MSR},
            {"id": "r4", "kind": "tick", "ref": str(snapshot.tick)},
            {"id": "r5", "kind": "obj", "ref": "OBJ-NOPE"},
        ]
    )
    coa, _ = _parse(payload, snapshot=snapshot)
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked)
    assert verdict.dropped_rationale == ("obj:OBJ-NOPE",)
    assert verdict.coverage_milli == 800
    assert verdict.coa.actions[0].ref == "r1"


def test_validate_checks_capability_reference_against_baked_tables() -> None:
    snapshot = _snapshot()
    good = _envelope(rationale=[{"id": "r1", "kind": "cap", "ref": "INDIRECT_FIRE"}])
    coa_good, _ = _parse(good, snapshot=snapshot)
    assert validate(coa_good, snapshot=snapshot, baked=snapshot.baked).dropped_rationale == ()
    bad = _envelope(rationale=[{"id": "r1", "kind": "cap", "ref": "TELEPORT"}])
    coa_bad, _ = _parse(bad, snapshot=snapshot)
    assert validate(coa_bad, snapshot=snapshot, baked=snapshot.baked).dropped_rationale == (
        "cap:TELEPORT",
    )


def test_validate_drops_band_and_ontology_refs_absent_from_baked_tables() -> None:
    snapshot = _snapshot()
    payload = _envelope(
        rationale=[
            {"id": "r1", "kind": "band", "ref": "RIDGE"},
            {"id": "r2", "kind": "band", "ref": "MOON"},
            {"id": "r3", "kind": "onto", "ref": "cap:JAMMING"},
        ]
    )
    coa, _ = _parse(payload, snapshot=snapshot)
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked)
    assert "band:MOON" in verdict.dropped_rationale
    assert "band:RIDGE" not in verdict.dropped_rationale
    assert "onto:cap:JAMMING" not in verdict.dropped_rationale


def test_validate_can_require_at_least_one_reference() -> None:
    snapshot = _snapshot()
    coa = from_orders((), snapshot=snapshot, coa_id="coa-000001-01")
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked, require_rationale=True)
    assert not verdict.ok
    assert any("rationale" in problem for problem in verdict.problems)


# ---------- 명령 정리 ----------


def test_validate_drops_action_on_unit_absent_from_cop() -> None:
    snapshot = _snapshot()
    payload = _envelope(
        actions=[
            {"kind": "move", "unit_id": "BLU-INF-999", "to": {"x": 6, "y": 10}},
            {"kind": "hold", "unit_id": BLUE_UNIT},
        ]
    )
    coa, _ = _parse(payload, snapshot=snapshot)
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked)
    assert verdict.dropped_actions == 1
    assert [action.kind for action in verdict.coa.actions] == ["hold"]


def test_validate_trims_over_max_orders_by_priority() -> None:
    snapshot = _snapshot()
    rows = _order_dicts(4)
    # 우선순위 3(후순위)인 항이 먼저 잘린다 — 좌석 상한을 3으로 낮춰 확인한다.
    rows[-1]["priority"] = 3
    coa, _ = _parse(rows, snapshot=snapshot)
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked, max_orders=3)
    assert verdict.trimmed == 1
    assert len(verdict.coa.actions) == 3
    assert all(action.order.priority != 3 for action in verdict.coa.actions)
    default = validate(coa, snapshot=snapshot, baked=snapshot.baked)
    assert default.trimmed == 0
    assert len(default.coa.actions) == 4


def test_validate_keeps_last_order_for_the_same_unit() -> None:
    snapshot = _snapshot()
    payload = [
        {"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 4, "y": 9}},
        {"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 7, "y": 10}},
    ]
    coa, _ = _parse(payload, snapshot=snapshot)
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked)
    assert len(verdict.coa.actions) == 1
    assert verdict.coa.actions[0].target == (7, 10)
    assert verdict.dropped_actions == 1


# ---------- 트리거·승인 강제 (N-29) ----------


def test_validate_forces_approval_for_fires_in_restricted_zone() -> None:
    snapshot = _snapshot()
    coa, _ = _parse(_envelope(), snapshot=snapshot)
    verdict = validate(
        coa, snapshot=snapshot, baked=snapshot.baked, restricted_zones=[TARGET_SECTOR]
    )
    assert verdict.forced == ("fires_in_restricted_zone",)
    assert verdict.coa.approval_required is True
    assert "fires_in_restricted_zone" in verdict.coa.approval_reasons


def test_validate_keeps_agent_reported_approval_but_never_lowers_it() -> None:
    snapshot = _snapshot()
    payload = _envelope(approval={"required": True, "reasons": ["ew_jamming"]})
    coa, _ = _parse(payload, snapshot=snapshot)
    # 잼 명령이 없어도 에이전트가 신고한 요구는 올라간 채로 남는다(내릴 수만 없다).
    verdict = validate(coa, snapshot=snapshot, baked=snapshot.baked)
    assert verdict.coa.approval_required is True
    assert verdict.coa.approval_reasons == ("ew_jamming",)
    assert verdict.forced == ()


def test_triggers_by_action_marks_only_the_firing_action() -> None:
    snapshot = _snapshot()
    coa, _ = _parse(_envelope(), snapshot=snapshot)
    per_action = triggers_by_action(coa, restricted_zones=[TARGET_SECTOR])
    assert per_action[0] == ()
    assert per_action[1] == ("fires_in_restricted_zone",)


def test_triggers_formation_withdraw_needs_a_batch() -> None:
    snapshot = _snapshot()
    single = from_orders((), snapshot=snapshot, coa_id="coa-000001-01")
    withdraw = [
        {"kind": "withdraw", "unit_id": BLUE_UNIT, "to": {"x": 3, "y": 9}},
    ]
    one, _ = _parse(withdraw, snapshot=snapshot)
    assert "formation_withdraw" not in triggers_by_action(one)[0]
    two, _ = _parse(
        [
            *withdraw,
            {"kind": "withdraw", "unit_id": "BLU-INF-102", "to": {"x": 3, "y": 9}},
        ],
        snapshot=snapshot,
    )
    per_action = triggers_by_action(two)
    assert per_action[0] == ("formation_withdraw",)
    assert per_action[1] == ("formation_withdraw",)
    assert single.actions == ()


def test_triggers_reserve_commit_only_on_first_commitment() -> None:
    snapshot = _snapshot()
    coa, _ = _parse(
        [{"kind": "move", "unit_id": BLUE_UNIT, "to": {"x": 5, "y": 9}}], snapshot=snapshot
    )
    assert triggers_by_action(coa, reserve_units=[BLUE_UNIT])[0] == ("reserve_commit",)
    committed = triggers_by_action(coa, reserve_units=[BLUE_UNIT], committed_reserve=[BLUE_UNIT])
    assert committed[0] == ()


def test_coa_triggers_objective_priority_change_needs_a_previous_coa() -> None:
    snapshot = _snapshot()
    coa, _ = _parse(_envelope(), snapshot=snapshot)
    assert "objective_priority_change" not in coa_triggers(coa)
    same = coa_triggers(coa, previous_priorities=coa.intent.priorities)
    assert "objective_priority_change" not in same
    changed = coa_triggers(coa, previous_priorities=(f"msr:{MSR}",))
    assert "objective_priority_change" in changed


def test_triggers_sortie_and_jamming_are_action_level() -> None:
    snapshot = _snapshot()
    coa, problems = _parse(
        [
            {"kind": "sortie", "role": "CAS", "sector": {"x": 9, "y": 7}},
            {"kind": "jam", "unit_id": BLUE_EW, "target": {"x": 12, "y": 8}},
        ],
        snapshot=snapshot,
    )
    assert problems == ()
    per_action = triggers_by_action(coa)
    assert per_action[0] == ("sortie_commit",)
    assert per_action[1] == ("ew_jamming",)


def test_coa_action_reports_formation_and_sector() -> None:
    snapshot = _snapshot()
    coa, _ = _parse(
        [{"kind": "defend", "unit_id": BLUE_UNIT, "sector": {"x": 6, "y": 10}}],
        snapshot=snapshot,
    )
    action = coa.actions[0]
    assert isinstance(action, CoaAction)
    assert action.formation_id == BLUE_FORMATION
    assert action.target == (6, 10)


def test_parse_rejects_non_envelope_payload() -> None:
    coa, problems = _parse("not a coa")
    assert coa.actions == ()
    assert problems and "neither" in problems[0]


@pytest.mark.parametrize("level", ["low", "moderate", "high"])
def test_parse_keeps_known_risk_levels(level: str) -> None:
    coa, problems = _parse(_envelope(risk={"level": level, "drivers": [], "note": ""}))
    assert problems == ()
    assert coa.risk.level == level
