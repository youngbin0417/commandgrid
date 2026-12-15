"""진영별 모델 예산 — 기본 무제한(None) + 소비는 항상 기록 (D-7, SPEC §1.4).

상한은 설정으로만 켠다. 엔진이 아니라 하네스가 초과분을 끊고 사유를 `BudgetUsage`에 남긴다.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..core.agents import AgentQuota, BudgetUsage
from ..core.ids import Side

SIDES: tuple[Side, ...] = ("BLUE", "RED")


@dataclass(frozen=True)
class PriceCard:
    """1,000토큰당 단가(**마이크로 USD** = 1e-6). 모델 이름은 설정에만 있고 코드에는 없다(D-4).

    밀리 단위로는 $0.14/M 모델(140 µUSD/1k)이 **0으로 접힌다** — 그래서 권위 단위를 마이크로로
    올렸다(SD-7). `usd_milli_per_1k_*`는 deprecated 입력이고, 주어지면 micro로 환산한다.
    `usd_micro_per_1k_in_cached`가 있으면 prompt caching으로 맞힌 입력 토큰에 그 단가를 쓴다.
    """

    usd_micro_per_1k_in: int | None = None
    usd_micro_per_1k_out: int | None = None
    usd_micro_per_1k_in_cached: int | None = None
    #: deprecated — 마이크로 단가가 없을 때만 쓰는 상한(보수적) 단가.
    usd_milli_per_1k_in: int = 0
    usd_milli_per_1k_out: int = 0
    usd_milli_per_1k_in_cached: int | None = None

    @property
    def micro_in(self) -> int:
        return (
            self.usd_milli_per_1k_in * 1000
            if self.usd_micro_per_1k_in is None
            else self.usd_micro_per_1k_in
        )

    @property
    def micro_out(self) -> int:
        return (
            self.usd_milli_per_1k_out * 1000
            if self.usd_micro_per_1k_out is None
            else self.usd_micro_per_1k_out
        )

    @property
    def micro_in_cached(self) -> int | None:
        if self.usd_micro_per_1k_in_cached is not None:
            return self.usd_micro_per_1k_in_cached
        if self.usd_milli_per_1k_in_cached is not None:
            return self.usd_milli_per_1k_in_cached * 1000
        return None

    @property
    def configured(self) -> bool:
        """단가표가 잡혔는가 — 0이면 비용이 0으로 남아 상한을 강제할 수 없다."""
        return self.micro_in > 0 or self.micro_out > 0

    def cost_micro(self, *, tokens_in: int, tokens_out: int, cached_tokens_in: int = 0) -> int:
        """호출 1회의 비용(µUSD). 토큰 수는 1k 기준으로 나누지 않고 곱한 뒤 1000으로 나눈다."""
        cached = min(max(0, cached_tokens_in), tokens_in)
        cached_rate = self.micro_in_cached
        if cached_rate is None or cached == 0:
            input_micro = tokens_in * self.micro_in
        else:
            input_micro = (tokens_in - cached) * self.micro_in + cached * cached_rate
        return (input_micro + tokens_out * self.micro_out) // 1000

    def cost_milli(self, *, tokens_in: int, tokens_out: int, cached_tokens_in: int = 0) -> int:
        """표시용 밀리달러 파생값(`micro // 1000`). 판정에는 쓰지 않는다."""
        return (
            self.cost_micro(
                tokens_in=tokens_in, tokens_out=tokens_out, cached_tokens_in=cached_tokens_in
            )
            // 1000
        )


class BudgetTracker:
    """호출·토큰·비용을 진영별로 누적한다. 상한이 걸린 진영은 초과 시 사유를 남긴다."""

    def __init__(
        self,
        quotas: dict[Side, AgentQuota] | None = None,
        *,
        price: PriceCard | None = None,
    ) -> None:
        self._price = price or PriceCard()
        self._quotas: dict[Side, AgentQuota] = {side: AgentQuota() for side in SIDES}
        for side, quota in (quotas or {}).items():
            self._quotas[side] = quota
        self._usage: dict[Side, BudgetUsage] = {side: BudgetUsage(side=side) for side in SIDES}

    @property
    def price(self) -> PriceCard:
        return self._price

    def quota(self, side: Side) -> AgentQuota:
        return self._quotas[side]

    def usage(self, side: Side) -> BudgetUsage:
        return self._usage[side]

    def blocked_reason(self, side: Side) -> str | None:
        """상한을 넘었으면 사유를 돌려주고 기록한다. 무제한이면 항상 None."""
        reason = self._usage[side].exhausted_by(self._quotas[side])
        if reason is not None:
            self._mark_exhausted(side, reason)
        return reason

    def charge(
        self,
        side: Side,
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cached_tokens_in: int = 0,
        latency_ms: int = 0,
        orders_dropped: int = 0,
        retries: int = 0,
    ) -> BudgetUsage:
        """호출 1회를 계상한다. 상한이 없어도 기록은 남긴다."""
        usage = self._usage[side].add(
            tokens_in=tokens_in,
            tokens_out=tokens_out,
            cached_tokens_in=cached_tokens_in,
            cost_micro=self._price.cost_micro(
                tokens_in=tokens_in, tokens_out=tokens_out, cached_tokens_in=cached_tokens_in
            ),
            latency_ms=latency_ms,
            orders_dropped=orders_dropped,
            retries=retries,
        )
        self._usage[side] = usage
        return usage

    def snapshot(self) -> tuple[BudgetUsage, ...]:
        return tuple(self._usage[side] for side in SIDES)

    def _mark_exhausted(self, side: Side, reason: str) -> None:
        usage = self._usage[side]
        if reason in usage.exhausted_reasons:
            return
        self._usage[side] = usage.model_copy(
            update={"exhausted_reasons": (*usage.exhausted_reasons, reason)}
        )
