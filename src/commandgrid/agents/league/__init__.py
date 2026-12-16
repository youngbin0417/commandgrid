"""지휘 에이전트 리그 — 순수 결정 모듈 (P4-4 모멘트 라우터부터).

여기 있는 코드는 **세계를 읽지 않는다.** 하네스가 사실(RouterContext)을 모아 넘기고, 이 리그가
판단(티어·사유)을 낸다. 그래야 라우팅을 같은 입력으로 다시 돌려 검증할 수 있다(N-22).
"""

from __future__ import annotations

from .router import (
    TIER_ORDER,
    RouterContext,
    TierPlan,
    UrgencySignals,
    UrgencyWeights,
    plan,
    plan_from_facts,
    urgency_score,
    urgency_terms,
)

__all__ = [
    "TIER_ORDER",
    "RouterContext",
    "TierPlan",
    "UrgencySignals",
    "UrgencyWeights",
    "plan",
    "plan_from_facts",
    "urgency_score",
    "urgency_terms",
]
