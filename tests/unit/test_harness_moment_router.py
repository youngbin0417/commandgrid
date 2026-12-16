"""단위: 모멘트 라우터 — 평시 `fast` vs 모멘트 `deep`, 예산·데드라인 가드, 순수성 (P4-4, 설계 §8).

라우터의 계약은 **순수 함수**다(N-22): 같은 컨텍스트 → 같은 계획, 클록·난수·네트워크 없음.
그래서 이 파일은 시간을 흉내 내지 않고, 입력만 바꿔 분기를 확인한다.
"""

from __future__ import annotations

import ast
from pathlib import Path

from commandgrid.agents.league import router
from commandgrid.agents.league.router import (
    RouterContext,
    TierPlan,
    UrgencySignals,
    UrgencyWeights,
    plan_from_facts,
    urgency_terms,
)

#: 2,000 ms 좌석 데드라인에서 두 티어가 모두 여유를 갖는 사전.
PRIORS = {"fast": 600, "deep": 900}
#: 부록 A 기본값.
SAFETY = 250


def _plan(**kwargs: object) -> TierPlan:
    facts: dict[str, object] = {
        "seat_id": "BLUE:TOC-C2",
        "role": "COMMANDER",
        "tick": 1200,
        "deadline_ms": 2000,
        "signals": UrgencySignals(),
        "prior_p95_ms": PRIORS,
        "cost_estimate_micro": {"fast": 100, "deep": 400},
        "tier_timeout_ms": {"fast": 1800, "deep": 2000},
        "max_output_tokens": {"fast": 800, "deep": 800},
        "safety_ms": SAFETY,
    }
    facts.update(kwargs)
    return plan_from_facts(**facts)  # type: ignore[arg-type]


def test_quiet_moment_picks_fast_and_keeps_deep_as_fallback() -> None:
    """평시에는 싼 `fast`를 고르고, 실패하면 `deep`으로 재시도할 여지를 남긴다(§8.3)."""
    plan = _plan()
    assert plan.tier == "fast"
    assert plan.reason == "fast_prior_fits"
    assert plan.fallback_tier == "deep"
    assert plan.escalated is False
    assert plan.deadline_margin_ms == 2000 - 600 - 250


def test_comms_severed_moment_escalates_to_deep() -> None:
    """통신 두절(가중치 3)은 임계(3)를 넘는 모멘트다 — 더 깊게 본다(§8.3)."""
    plan = _plan(signals=UrgencySignals(comms_severed=True))
    assert plan.tier == "deep"
    assert plan.reason == "deep_urgency"
    assert plan.urgency == 3
    assert plan.urgency_terms == ("comms_severed",)
    assert plan.escalated is True


def test_close_contact_alone_does_not_escalate() -> None:
    """근접 접촉(2)만으로는 임계(3)에 못 미친다 — 접촉은 흔하고, 티어를 올릴 근거는 아니다."""
    plan = _plan(signals=UrgencySignals(contact_distance=2))
    assert plan.tier == "fast"
    assert plan.urgency == 2


def test_budget_guard_keeps_fast_and_names_the_reason() -> None:
    """긴급하지만 `deep`을 살 돈이 없으면 `fast`로 가고 **사유를 숨기지 않는다**(§8.3 3)."""
    plan = _plan(signals=UrgencySignals(comms_severed=True), budget_micro_left=150)
    assert plan.tier == "fast"
    assert plan.reason == "budget_guard"
    assert plan.fallback_tier is None


def test_no_tier_fits_when_the_priors_miss_the_deadline() -> None:
    """어느 티어도 여유가 없으면 **부르지 않는다** — 타임아웃을 만들지 않는다(§8.5)."""
    plan = _plan(prior_p95_ms={"fast": 1900, "deep": 1950})
    assert plan.tier == "none"
    assert plan.reason == "no_tier_fits"
    assert plan.called is False
    assert plan.timeout_ms == 0
    assert plan.deadline_margin_ms == 2000 - 1900 - 250


def test_fixed_policy_holds_deep_regardless_of_urgency() -> None:
    """`fixed:deep` 대조군은 긴급도와 무관하게 `deep`을 쓴다(§13 P4-4)."""
    plan = _plan(policy="fixed", fixed_tier="deep")
    assert plan.tier == "deep"
    assert plan.reason == "fixed"
    assert plan.escalated is True


def test_fixed_policy_refuses_a_tier_that_cannot_make_the_deadline() -> None:
    """대조군도 데드라인 가드는 지난다 — '고정'이 '타임아웃'을 뜻하지는 않는다."""
    plan = _plan(policy="fixed", fixed_tier="deep", prior_p95_ms={"fast": 600, "deep": 1950})
    assert plan.tier == "none"
    assert plan.reason == "no_tier_fits"


def test_consecutive_timeouts_escalate() -> None:
    """연속 타임아웃이 임계를 넘으면 다음 관측에서 `deep`을 검토한다(§8.5)."""
    plan = _plan(consecutive_timeouts=2)
    assert plan.tier == "deep"
    assert plan.reason == "escalate_after_timeout"


def test_approval_pending_blocks_escalation() -> None:
    """승인 대기 중에는 결론을 바꾸지 않는다 — `deep`로 올리지 않는다(§8.1)."""
    plan = _plan(signals=UrgencySignals(comms_severed=True), approval_pending=1)
    assert plan.tier == "fast"
    assert plan.reason == "fast_prior_fits"


def test_prompt_over_cap_never_calls_a_model() -> None:
    """L4 — 프롬프트가 상한을 넘으면 티어를 고르지 않고 호출을 포기한다(N-26)."""
    plan = _plan(signals=UrgencySignals(comms_severed=True), prompt_over_cap=True)
    assert plan.tier == "none"
    assert plan.reason == "prompt_over_cap"


def test_urgency_terms_are_ordered_and_respect_weights() -> None:
    """항은 고정 순서로 나오고, 가중치 0인 항은 점수·기록에서 빠진다(행이 결정론이 되게)."""
    signals = UrgencySignals(
        comms_severed=True,
        msr_degraded=True,
        objective_lost=True,
        contact_distance=1,
        orders_last_2=(0, 0),
        intent_age_ticks=451,
        operator_override_last=True,
    )
    terms = urgency_terms(signals)
    assert terms == (
        "comms_severed",
        "msr_degraded",
        "objective_lost",
        "contact_within_3",
        "no_orders_last_2",
        "intent_age_over_450",
        "operator_override_last",
    )
    muted = urgency_terms(signals, weights=UrgencyWeights(contact_within_3=0))
    assert "contact_within_3" not in muted


def test_deep_is_held_once_it_was_the_last_two_picks() -> None:
    """임계 바로 아래에서 두 티어를 오가는 것은 판단이 아니다 — 최근 두 번이 `deep`이면 유지한다."""
    plan = _plan(signals=UrgencySignals(contact_distance=2), tier_history=("deep", "deep"))
    # 근접 접촉만으로 2가 되면(가중치 2) 임계 3 바로 아래다 — 유지 규칙이 `deep`을 지킨다.
    assert plan.urgency == 2
    assert plan.tier == "deep"
    assert _plan(signals=UrgencySignals(contact_distance=2)).tier == "fast"


def test_plan_is_reproducible_for_the_same_context() -> None:
    """같은 컨텍스트는 같은 계획을 낸다 — 라우팅이 재현된다는 주장의 최소 단위다."""
    ctx = RouterContext(
        seat_id="RED:TOC-C2",
        role="COMMANDER",
        tick=900,
        deadline_ms=2000,
        prior_p95_ms=PRIORS,
        urgency=3,
        urgency_terms=("comms_severed",),
        tier_history=("fast",),
    )
    assert router.plan(ctx) == router.plan(ctx)
    assert router.plan(ctx).tier == "deep"


def test_tier_caps_follow_the_seat_deadline() -> None:
    """티어 타임아웃은 실효 데드라인을 넘지 않는다(§8.2)."""
    plan = _plan(tier_timeout_ms={"fast": 1800, "deep": 5000})
    assert plan.timeout_ms == 1800
    deep = _plan(signals=UrgencySignals(comms_severed=True), tier_timeout_ms={"deep": 5000})
    assert deep.timeout_ms == 2000
    assert deep.max_output_tokens == 800


def test_router_module_has_no_clock_random_or_network_imports() -> None:
    """N-22 — 라우터는 순수 함수다. import 계약과 같은 금지 목록을 테스트로도 확인한다."""
    source = Path(router.__file__).read_text(encoding="utf-8")
    banned = {"time", "random", "os", "httpx", "openai", "asyncio", "socket", "secrets"}
    imported: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not (imported & banned), f"router imports forbidden modules: {imported & banned}"
