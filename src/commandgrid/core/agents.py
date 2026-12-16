from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from .orders import Order
from .snapshot import FogOfWarSnapshot


class AgentDescriptor(BaseModel):
    """어댑터 자기소개. 매치 로그·Evals 리포트가 이 값으로 모델을 식별한다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    agent_id: str = Field(pattern=r"^[a-z0-9_-]{3,40}$")
    kind: Literal["RULE_BOT", "LLM", "HUMAN", "REPLAY"]
    protocol_version: Literal[1] = 1
    model: str | None = None
    endpoint_host: str | None = None  # 호스트만. 경로·키는 절대 넣지 않는다
    max_latency_ms: int = Field(default=4000, ge=50, le=120_000)
    max_orders: int = Field(default=8, ge=1, le=12)


class AgentQuota(BaseModel):
    """한 진영의 모델 예산. **기본값은 무제한(None)** — 비용은 추적만 한다 (Q-5 확정).

    상한은 설정으로만 켠다. 엔진이 아니라 하네스가 초과분을 끊고 `BudgetUsage`에 남긴다.
    비용 상한의 권위 단위는 **마이크로 USD(1e-6)** 다(SD-7). $0.14/M 모델은 1k토큰당 140 µUSD라
    밀리 단위에서는 0으로 접히지만 마이크로 단위에서는 그대로 남는다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_calls: int | None = Field(default=None, ge=1)
    max_tokens_in: int | None = Field(default=None, ge=1)
    max_tokens_out: int | None = Field(default=None, ge=1)
    #: 비용 상한(1e-6 USD).
    max_cost_usd_micro: int | None = Field(default=None, ge=0)
    #: deprecated — `max_cost_usd_micro`를 쓴다. 마이크로로 환산해 같은 자리에서 판정한다.
    max_cost_usd_milli: int | None = Field(default=None, ge=0)

    def unlimited(self) -> bool:
        return all(
            limit is None
            for limit in (
                self.max_calls,
                self.max_tokens_in,
                self.max_tokens_out,
                self.max_cost_usd_micro,
                self.max_cost_usd_milli,
            )
        )

    def cost_limit(self) -> tuple[int | None, str]:
        """(마이크로 상한, 판정 사유 이름). 설정된 단위를 그대로 보고한다."""
        if self.max_cost_usd_micro is not None:
            return self.max_cost_usd_micro, "max_cost_usd_micro"
        if self.max_cost_usd_milli is not None:
            return self.max_cost_usd_milli * 1000, "max_cost_usd_milli"
        return None, "max_cost_usd_micro"


class BudgetUsage(BaseModel):
    """진영별 소비 기록. 상한이 없어도 항상 남긴다(§1.4 manifest·metrics).

    `cached_tokens_in`은 prompt caching이 맞힌 입력 토큰, `latency_ms_total`은 모델 호출에
    쓴 누적 시간, `orders_dropped`는 스키마 위반으로 **엔진에 도달하지 못한** 명령 수다.
    셋 다 세어 두어야 `order_validity`와 캐시 히트율을 모의 성공 없이 계산할 수 있다(§6.3).

    비용은 **마이크로 USD 정수**가 권위 값이고, `cost_usd_milli`는 표시용 파생값(`micro//1000`)이다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    side: Literal["BLUE", "RED"]
    calls: int = Field(default=0, ge=0)
    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    cached_tokens_in: int = Field(default=0, ge=0)
    cost_usd_micro: int = Field(default=0, ge=0)
    cost_usd_milli: int = Field(default=0, ge=0)
    latency_ms_total: int = Field(default=0, ge=0)
    orders_dropped: int = Field(default=0, ge=0)
    retries: int = Field(default=0, ge=0)
    exhausted_reasons: tuple[str, ...] = ()

    def add(
        self,
        *,
        tokens_in: int = 0,
        tokens_out: int = 0,
        cost_micro: int = 0,
        cached_tokens_in: int = 0,
        latency_ms: int = 0,
        orders_dropped: int = 0,
        retries: int = 0,
    ) -> BudgetUsage:
        spent_micro = self.cost_usd_micro + cost_micro
        return self.model_copy(
            update={
                "calls": self.calls + 1,
                "tokens_in": self.tokens_in + tokens_in,
                "tokens_out": self.tokens_out + tokens_out,
                "cached_tokens_in": self.cached_tokens_in + cached_tokens_in,
                "cost_usd_micro": spent_micro,
                "cost_usd_milli": spent_micro // 1000,
                "latency_ms_total": self.latency_ms_total + latency_ms,
                "orders_dropped": self.orders_dropped + orders_dropped,
                "retries": self.retries + retries,
            }
        )

    @property
    def cost_usd(self) -> float:
        """표시용 USD — 판정·예산은 `cost_usd_micro`를 쓴다."""
        return round(self.cost_usd_micro / 1_000_000, 6)

    def exhausted_by(self, quota: AgentQuota) -> str | None:
        """상한이 켜져 있고 넘었으면 사유를 돌려준다. 무제한이면 항상 None."""
        if quota.max_calls is not None and self.calls >= quota.max_calls:
            return "max_calls"
        if quota.max_tokens_in is not None and self.tokens_in >= quota.max_tokens_in:
            return "max_tokens_in"
        if quota.max_tokens_out is not None and self.tokens_out >= quota.max_tokens_out:
            return "max_tokens_out"
        cost_limit, reason = quota.cost_limit()
        if cost_limit is not None and self.cost_usd_micro >= cost_limit:
            return reason
        return None


class PreparedPrompt(BaseModel):
    """하네스가 예산에 맞춰 **확정한** 프롬프트 한 쌍(정적 prefix + 동적 payload).

    섹션 조립·절삭·상한 판정은 하네스(`harness/prompt_budget.py`)가 소유한다(설계 §7.2·N-26).
    어댑터는 이 바이트를 **그대로** 보낸다 — 어댑터가 제 접두를 다시 만들면 캐시 키와 예산 계상이
    갈라져서 "쟀던 것"과 "보낸 것"이 달라진다.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    prefix: str
    payload: str


@runtime_checkable
class AgentAdapter(Protocol):
    """표준 어댑터. 동기 구현은 하네스가 스레드에서 돌리고 데드라인을 강제한다."""

    def describe(self) -> AgentDescriptor: ...

    def observe(self, snapshot: FogOfWarSnapshot) -> list[Order]: ...


@runtime_checkable
class AsyncAgentAdapter(Protocol):
    """LLM/원격 어댑터용. `observe`는 asyncio에서 직접 await 된다."""

    def describe(self) -> AgentDescriptor: ...

    async def observe(self, snapshot: FogOfWarSnapshot) -> list[Order]: ...


@runtime_checkable
class PromptAwareAdapter(Protocol):
    """자기 프롬프트를 **섹션으로 드러내는** 어댑터(LLM).

    하네스는 이 세 가지로 상한을 강제한다(설계 §7, N-26).

    - `prompt_sections`: 정적 prefix를 섹션 이름 → 텍스트로 나눈 것. 섹션은 예산표(§7.1)의 단위다.
    - `static_prefix(drop=...)`: 섹션 일부를 뺀 prefix **바이트**. 같은 인자면 언제나 같은
      문자열이라 프롬프트 캐시가 깨지지 않는다(삭제 집합도 캐시 키의 일부다).
    - `observe(prompt=...)`: 하네스가 확정한 `PreparedPrompt`를 그대로 보낸다.
    """

    def describe(self) -> AgentDescriptor: ...

    def prompt_sections(self, snapshot: FogOfWarSnapshot) -> Mapping[str, str]: ...

    def static_prefix(self, snapshot: FogOfWarSnapshot, *, drop: tuple[str, ...] = ()) -> str: ...

    async def observe(
        self, snapshot: FogOfWarSnapshot, *, prompt: PreparedPrompt | None = None
    ) -> list[Order]: ...
