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


# --- 마이크로 USD 정밀도 (SD-7) ------------------------------------------------


def test_cheap_model_does_not_collapse_to_zero() -> None:
    """$0.14/M 입력 = 140 µUSD/1k. 밀리 단위로는 0이지만 마이크로는 값을 지킨다.

    이 테스트가 P4-0 비용 계약의 이유다: fast 티어를 싼 모델로 두면 비용 축이 0으로 접혀
    `cost_per_decision`이 사라진다.
    """
    price = PriceCard(usd_micro_per_1k_in=140, usd_micro_per_1k_out=280)
    micro = price.cost_micro(tokens_in=1_000, tokens_out=500, cached_tokens_in=0)
    assert micro == 140 + 140  # 1,000 in + 500 out
    assert micro > 0
    assert price.cost_milli(tokens_in=1_000, tokens_out=500) == 0  # 밀리 표시는 접힌다

    tracker = BudgetTracker(price=price)
    tracker.charge("BLUE", tokens_in=1_000, tokens_out=500)
    usage = tracker.usage("BLUE")
    assert usage.cost_usd_micro == 280
    assert usage.cost_usd_milli == 0  # 표시용 파생값일 뿐이다
    assert usage.cost_usd == 0.00028


def test_cached_input_tokens_use_the_cached_micro_rate() -> None:
    price = PriceCard(
        usd_micro_per_1k_in=140,
        usd_micro_per_1k_out=280,
        usd_micro_per_1k_in_cached=35,
    )
    micro = price.cost_micro(tokens_in=1_000, tokens_out=0, cached_tokens_in=800)
    assert micro == 800 * 35 // 1000 + 200 * 140 // 1000  # 28 + 28


def test_milli_price_card_is_read_as_micro() -> None:
    """deprecated 밀리 단가는 마이크로로 환산해 같은 계산을 한다(하위 호환)."""
    milli = PriceCard(usd_milli_per_1k_in=2, usd_milli_per_1k_out=8)
    micro = PriceCard(usd_micro_per_1k_in=2_000, usd_micro_per_1k_out=8_000)
    for card in (milli, micro):
        assert card.cost_micro(tokens_in=1_000, tokens_out=500) == 2_000 + 4_000
    # 마이크로 단가가 있으면 그 값이 이긴다.
    both = PriceCard(usd_micro_per_1k_in=140, usd_milli_per_1k_in=1, usd_micro_per_1k_out=140)
    assert both.cost_micro(tokens_in=1_000, tokens_out=0) == 140


def test_cost_cap_blocks_in_micro_usd() -> None:
    tracker = BudgetTracker(
        {"BLUE": AgentQuota(max_cost_usd_micro=200)},
        price=PriceCard(usd_micro_per_1k_in=140, usd_micro_per_1k_out=280),
    )
    tracker.charge("BLUE", tokens_in=1_000, tokens_out=500)
    assert tracker.usage("BLUE").cost_usd_micro == 280
    assert tracker.blocked_reason("BLUE") == "max_cost_usd_micro"


def test_micro_cap_sees_spend_that_milli_cap_would_miss() -> None:
    """같은 호출(280 µUSD)이 밀리 상한(1 milli = 1,000 µUSD)은 통과하고 250 µUSD에서는 걸린다."""
    price = PriceCard(usd_micro_per_1k_in=140, usd_micro_per_1k_out=280)
    loose = BudgetTracker({"BLUE": AgentQuota(max_cost_usd_milli=1)}, price=price)
    tight = BudgetTracker({"BLUE": AgentQuota(max_cost_usd_micro=250)}, price=price)
    for tracker in (loose, tight):
        tracker.charge("BLUE", tokens_in=1_000, tokens_out=500)
    assert loose.blocked_reason("BLUE") is None
    assert tight.blocked_reason("BLUE") == "max_cost_usd_micro"
