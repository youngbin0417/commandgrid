"""단위: 예산 추적 — 기본 무제한 + 항상 기록, 상한은 설정으로만 (D-7)."""

from __future__ import annotations

from commandgrid.core.agents import AgentQuota
from commandgrid.harness.budget import BudgetTracker, PriceCard


def test_default_quota_is_unlimited_and_usage_is_tracked() -> None:
    tracker = BudgetTracker()
    assert tracker.quota("BLUE").unlimited()
    assert tracker.blocked_reason("BLUE") is None
    for _ in range(3):
        tracker.charge("BLUE", tokens_in=100, tokens_out=20)
    usage = tracker.usage("BLUE")
    assert usage.calls == 3
    assert usage.tokens_in == 300
    assert usage.tokens_out == 60
    assert usage.cost_usd_milli == 0
    assert usage.exhausted_reasons == ()


def test_price_card_accumulates_cost_milli() -> None:
    tracker = BudgetTracker(price=PriceCard(usd_milli_per_1k_in=2, usd_milli_per_1k_out=8))
    tracker.charge("RED", tokens_in=1000, tokens_out=500)
    # 1000 * 2 / 1000 + 500 * 8 / 1000 = 2 + 4
    assert tracker.usage("RED").cost_usd_milli == 6
    assert tracker.price.usd_milli_per_1k_out == 8


def test_call_cap_blocks_and_records_reason_once() -> None:
    tracker = BudgetTracker({"BLUE": AgentQuota(max_calls=1)})
    assert tracker.blocked_reason("BLUE") is None
    tracker.charge("BLUE")
    assert tracker.blocked_reason("BLUE") == "max_calls"
    assert tracker.blocked_reason("BLUE") == "max_calls"
    assert tracker.usage("BLUE").exhausted_reasons == ("max_calls",)


def test_token_cap_blocks_out_of_calls() -> None:
    tracker = BudgetTracker({"RED": AgentQuota(max_tokens_out=10)})
    tracker.charge("RED", tokens_out=10)
    assert tracker.blocked_reason("RED") == "max_tokens_out"


def test_cost_cap_blocks_in_milli_usd() -> None:
    tracker = BudgetTracker(
        {"BLUE": AgentQuota(max_cost_usd_milli=5)},
        price=PriceCard(usd_milli_per_1k_in=10, usd_milli_per_1k_out=0),
    )
    tracker.charge("BLUE", tokens_in=1000)
    assert tracker.usage("BLUE").cost_usd_milli == 10
    assert tracker.blocked_reason("BLUE") == "max_cost_usd_milli"


def test_snapshot_is_sorted_and_immutable() -> None:
    tracker = BudgetTracker()
    tracker.charge("RED")
    snapshot = tracker.snapshot()
    assert [usage.side for usage in snapshot] == ["BLUE", "RED"]
    assert snapshot[1].calls == 1
    # 기록은 복사본이다 — 이후 호출이 과거 스냅샷을 바꾸지 않는다.
    tracker.charge("RED")
    assert snapshot[1].calls == 1
    assert tracker.usage("RED").calls == 2
