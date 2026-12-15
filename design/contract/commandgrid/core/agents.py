from __future__ import annotations

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from .ids import PROTOCOL_VERSION
from .orders import Order
from .snapshot import FogOfWarSnapshot


class AgentDescriptor(BaseModel):
    """어댑터 자기소개. 매치 로그·Evals 리포트가 이 값으로 모델을 식별한다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    agent_id: str = Field(pattern=r"^[a-z0-9_-]{3,40}$")
    kind: Literal["RULE_BOT", "LLM", "HUMAN", "REPLAY"]
    protocol_version: Literal[1] = PROTOCOL_VERSION
    model: str | None = None
    endpoint_host: str | None = None  # 호스트만. 경로·키는 절대 넣지 않는다
    max_latency_ms: int = Field(default=4000, ge=50, le=120_000)
    max_orders: int = Field(default=8, ge=1, le=12)


class AgentQuota(BaseModel):
    """한 진영의 모델 예산. 초과분은 엔진이 아니라 하네스가 끊는다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_calls: int = Field(default=600, ge=1)
    max_tokens_in: int = Field(default=1_000_000, ge=1)
    max_tokens_out: int = Field(default=240_000, ge=1)
    max_cost_usd_milli: int = Field(default=800, ge=0)  # 1/1000 USD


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
