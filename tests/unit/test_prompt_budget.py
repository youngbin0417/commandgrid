"""프롬프트 예산 계약 — 추정·사다리·건너뛰기·계상 (설계 §7, N-26).

여기서 고정하는 것은 셋이다.

1. 추정은 `ceil(utf8_bytes / 4)`다 — 한국어를 문자 수로 세면 과소평가된다.
2. 사다리는 `L1d → L2 → L3 → L4` 순서로만 내려가고, 실제로 조립한 바이트로 다시 잰다.
3. 다 잘라도 넘으면 **부르지 않는다**(`SKIPPED` + `prompt_over_cap`) — 넘긴 채로 "지켰다"고
   쓰지 않는다.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from commandgrid.core.snapshot import estimate_tokens
from commandgrid.harness.prompt_budget import (
    LADDER,
    OVER_CAP_REASON,
    PROMPT_CAP_TOKENS,
    SECTION_CAPS,
    PromptPlan,
    PromptTelemetry,
    assemble,
    estimate_sections,
    trim_payload,
)


def _unit_table(rows: int = 3) -> dict[str, Any]:
    return {
        "fields": ["unit_id", "kind", "posture", "strength"],
        "rows": [[f"BLU-INF-{100 + index}", "INFANTRY", "HOLD", 1000] for index in range(rows)],
    }


def _payload(*, contacts: int = 0, events: int = 0) -> str:
    data: dict[str, Any] = {
        "own_units": _unit_table(),
        "contacts": [
            {
                "track_id": f"T-{index + 1:03d}",
                "kind_guess": "INFANTRY",
                "sector_estimate": [4, 8],
                "uncertainty": 1,
                "confidence": 850,
                "age_ticks": 12,
            }
            for index in range(contacts)
        ],
        "events": [
            {
                "tick": 10 * index,
                "kind": "COMMS_SEVERED",
                "sector": [15, 7],
                "summary": "artillery 4 rounds",
            }
            for index in range(events)
        ],
        "tick": 900,
    }
    return json.dumps(data, sort_keys=True, separators=(",", ":"))


def _prefix(drop: tuple[str, ...] = ()) -> str:
    """삭제 집합을 반영하는 조립자 — 실제 어댑터의 `static_prefix(drop=)`와 같은 규약."""
    sections = {"system": "S" * 40, "playbook": "P" * 400, "memory": "M" * 200}
    return "\n\n".join(text for name, text in sections.items() if name not in drop)


def _sections() -> dict[str, str]:
    return {"system": "S" * 40, "playbook": "P" * 400, "memory": "M" * 200}


def test_estimate_tokens_counts_utf8_bytes() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2  # ceil(5/4)
    assert estimate_tokens("가나") == 2  # 6바이트 — 문자 수(2)와 우연히 같지만 바이트로 센다
    assert estimate_tokens("계곡 도로") == 4  # 13바이트 → ceil(13/4)
    assert estimate_tokens("가" * 100) == 75  # 300바이트


def test_assemble_passes_untouched_under_cap() -> None:
    payload = _payload(contacts=4, events=2)
    plan = assemble(
        sections=_sections(), payload=payload, build_prefix=_prefix, cap_tokens=PROMPT_CAP_TOKENS
    )

    assert plan.budget.trims == ()
    assert plan.budget.dropped == ()
    assert plan.skipped is False
    assert plan.payload == payload
    assert plan.prefix == _prefix()
    assert plan.budget.estimated_tokens == estimate_tokens(plan.prefix) + estimate_tokens(payload)


def test_l1d_folds_constant_columns_and_keeps_values() -> None:
    trimmed = json.loads(trim_payload(_payload(), "L1d.unit_rows"))

    table = trimmed["own_units"]
    # 모든 행이 같던 `kind`·`posture`·`strength`는 표 머리(`constant`)에 한 번만 남는다.
    assert table["fields"] == ["unit_id"]
    assert table["constant"] == {"kind": "INFANTRY", "posture": "HOLD", "strength": 1000}
    assert [row for row in table["rows"]] == [["BLU-INF-100"], ["BLU-INF-101"], ["BLU-INF-102"]]


def test_l2_drops_the_oldest_events_and_contacts() -> None:
    """접촉은 최신이 앞(끝에서 자른다), 사건은 시간순(앞에서 자른다) — 오래된 것부터 버린다."""
    payload = _payload(contacts=20, events=12)

    contacts_12 = json.loads(trim_payload(payload, "L2.contacts_12"))
    assert [row["track_id"] for row in contacts_12["contacts"]][-1] == "T-012"

    events_8 = json.loads(trim_payload(payload, "L2.events_8"))
    assert [row["tick"] for row in events_8["events"]] == [40, 50, 60, 70, 80, 90, 100, 110]


def test_ladder_records_stages_in_order_until_it_fits() -> None:
    payload = _payload(contacts=20, events=12)
    base = estimate_tokens(_prefix()) + estimate_tokens(payload)
    assert base > 400

    plan = assemble(sections=_sections(), payload=payload, build_prefix=_prefix, cap_tokens=430)

    assert plan.budget.estimated_tokens <= 430
    assert plan.budget.trims[:2] == ("L1d.unit_rows", "L2.contacts_12")
    # 사다리는 위에서부터 차례로 — 뒤 단계만 건너뛰어 먼저 적용되는 일은 없다.
    assert plan.budget.trims == LADDER[: len(plan.budget.trims)]
    # 상한 아래로 내려간 뒤의 단계는 손대지 않았다 — 정보를 공짜로 버리지 않는다.
    assert plan.budget.trims[-1] in {"L2.events_8", "L2.events_4", "L3.playbook", "L3.memory"}


def test_l3_drops_the_playbook_section_and_freezes_the_prefix() -> None:
    payload = _payload()
    plan = assemble(
        sections=_sections(),
        payload=payload,
        build_prefix=_prefix,
        cap_tokens=estimate_tokens(_prefix()) + estimate_tokens(payload) - 10,
    )

    assert "L3.playbook" in plan.budget.trims
    assert plan.budget.dropped == ("playbook",)
    assert "P" * 400 not in plan.prefix
    assert plan.prefix == _prefix(("playbook",))
    assert "playbook" not in plan.budget.sections
    assert plan.skipped is False


def test_l4_skips_when_nothing_fits() -> None:
    plan = assemble(
        sections=_sections(),
        payload=_payload(contacts=20, events=12),
        build_prefix=_prefix,
        cap_tokens=50,
    )

    assert plan.skipped is True
    assert plan.budget.over_cap is True
    assert plan.budget.reason == OVER_CAP_REASON
    assert plan.budget.estimated_tokens > 50
    # 상한을 넘긴 관측은 여전히 그 계상 값을 들고 있다 — 0으로 만들지 않는다.
    assert plan.budget.estimated_tokens == estimate_tokens(plan.prefix) + estimate_tokens(
        plan.payload
    )


def test_over_cap_plan_is_a_skip_not_a_call() -> None:
    plan: PromptPlan = assemble(
        sections=_sections(), payload=_payload(), build_prefix=_prefix, cap_tokens=10
    )
    assert plan.budget.skipped is True
    assert plan.skipped is True
    assert plan.budget.record()["over_cap"] is True


def test_snapshot_section_cap_is_reported_separately() -> None:
    """동적 섹션이 제 가이드(890)를 넘으면 계상에 드러난다 — 총합 상한과 다른 사실이다(§7.1)."""
    plan = assemble(
        sections=_sections(),
        payload=_payload(contacts=24, events=12),
        build_prefix=_prefix,
        cap_tokens=PROMPT_CAP_TOKENS,
    )

    assert plan.budget.sections["snapshot"] > SECTION_CAPS["snapshot"]
    assert "snapshot" in plan.budget.sections_over
    # 총합은 상한 아래다 — 섹션 가이드 초과는 "호출하지 않는다"와 다른 사건이다.
    assert plan.skipped is False
    assert set(plan.budget.sections) == {"system", "playbook", "memory", "snapshot"}


@pytest.mark.parametrize("cap", [PROMPT_CAP_TOKENS, 1200])
def test_trim_payload_is_deterministic(cap: int) -> None:
    payload = _payload(contacts=20, events=12)
    first = assemble(sections=_sections(), payload=payload, build_prefix=_prefix, cap_tokens=cap)
    second = assemble(sections=_sections(), payload=payload, build_prefix=_prefix, cap_tokens=cap)

    assert first.payload == second.payload
    assert first.prefix == second.prefix
    assert first.budget == second.budget


def test_unknown_trim_stage_fails_loudly() -> None:
    with pytest.raises(ValueError):
        trim_payload(_payload(), "L9.telepathy")


def test_cap_must_be_positive() -> None:
    with pytest.raises(ValueError):
        assemble(sections=_sections(), payload=_payload(), build_prefix=_prefix, cap_tokens=0)


def test_estimate_sections_uses_the_same_estimator() -> None:
    sections = {"system": "a" * 8, "ontology": "가" * 4}
    assert estimate_sections(sections) == {"system": 2, "ontology": 3}


def test_telemetry_counts_skips_and_trims_against_planned() -> None:
    telemetry = PromptTelemetry()
    ok = assemble(
        sections=_sections(),
        payload=_payload(contacts=20, events=12),
        build_prefix=_prefix,
        cap_tokens=430,
    )
    skipped = assemble(
        sections=_sections(), payload=_payload(), build_prefix=_prefix, cap_tokens=10
    )

    telemetry.note(ok, executed=True)
    telemetry.note(skipped, executed=False)
    summary = telemetry.summary()

    assert summary["planned"] == 2
    assert summary["executed"] == 1
    assert summary["skipped"] == 1
    assert summary["over_cap_rate"] == 0.5
    # 절삭률의 분모는 **계획한 관측 수**다 — 건너뛴 관측에서도 사다리는 돌았다.
    assert summary["trim_rate"] == round((len(ok.budget.trims) + len(skipped.budget.trims)) / 2, 4)
    assert summary["trims"]["L1d.unit_rows"] == 2  # 두 관측 모두 유닛 행을 접었다
    assert summary["estimates"] == [ok.budget.estimated_tokens, skipped.budget.estimated_tokens]
