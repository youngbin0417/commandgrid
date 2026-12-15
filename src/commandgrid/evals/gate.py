"""`[T2]` 실측 게이트 — `CG_ALLOW_REAL` + `CG_MAX_USD` (AGENTS §6.5).

실 모델 호출은 **플래그와 상한이 둘 다 있어야** 지나간다. 하나라도 없으면 매치를 한 판도 돌리기
전에 멈추고, 무엇을 설정해야 하는지 이름으로 알려 준다(값은 절대 출력하지 않는다, N-13).

이 게이트가 막는 사고는 두 가지다.

- 결제: 상한 없이 스위트를 돌려 예상치 못한 청구서.
- 주장: 스텁·룰봇 결과를 `[T2]`로 승격해 "모델 성능"으로 읽히게 하는 것(N-15).
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

ENV_ALLOW_REAL: str = "CG_ALLOW_REAL"
ENV_MAX_USD: str = "CG_MAX_USD"
#: `CG_ALLOW_REAL`이 참으로 읽는 값. "1"만 통과시킨다(오타로 켜지지 않게).
ALLOW_REAL_VALUE: str = "1"


class RealGateError(RuntimeError):
    """실측 게이트를 통과하지 못했다. CLI는 이 예외를 그대로 사용자에게 보여 준다."""


class GateDecision(BaseModel):
    """게이트 판정. 리포트에 그대로 남아 "이 수치가 어느 조건에서 나왔는가"를 밝힌다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    real: bool = False
    allow_real: bool = False
    max_usd: float | None = None
    #: 상한의 권위 단위는 마이크로 USD(1e-6). 예산 판정은 이 값을 쓴다(SD-7).
    max_usd_micro: int | None = None
    #: deprecated 표시용 파생값(`max_usd_micro // 1000`).
    max_usd_milli: int | None = None
    allow_source: str = "default"
    max_usd_source: str = "default"


def _env_flag(env: Mapping[str, str]) -> tuple[bool, str]:
    value = env.get(ENV_ALLOW_REAL)
    if value is None:
        return False, "default"
    return value.strip() == ALLOW_REAL_VALUE, "env"


def _env_usd(env: Mapping[str, str]) -> tuple[float | None, str]:
    raw = env.get(ENV_MAX_USD)
    if raw is None or not raw.strip():
        return None, "default"
    try:
        return float(raw), "env"
    except ValueError as exc:
        raise RealGateError(
            f"{ENV_MAX_USD} must be a number of USD (for example 0.05); got {raw!r}"
        ) from exc


@dataclass(frozen=True)
class RealGate:
    """플래그·상한 해석 결과. CLI 값이 환경변수보다 우선한다."""

    allow_real: bool
    max_usd: float | None
    allow_source: str = "default"
    max_usd_source: str = "default"

    @classmethod
    def resolve(
        cls,
        *,
        allow_real: bool | None = None,
        max_usd: float | None = None,
        env: Mapping[str, str] | None = None,
    ) -> RealGate:
        source = os.environ if env is None else env
        env_allow, env_allow_source = _env_flag(source)
        env_usd, env_usd_source = _env_usd(source)
        if allow_real is None:
            resolved_allow, allow_where = env_allow, env_allow_source
        else:
            resolved_allow, allow_where = allow_real, "cli"
        if max_usd is None:
            resolved_usd, usd_where = env_usd, env_usd_source
        else:
            resolved_usd, usd_where = max_usd, "cli"
        return cls(
            allow_real=resolved_allow,
            max_usd=resolved_usd,
            allow_source=allow_where,
            max_usd_source=usd_where,
        )

    def evaluate(self, *, needs_real: bool) -> GateDecision:
        """실측이 필요한 스위트인가. 필요하면 통과시키고, 아니면 `RealGateError`."""
        if not needs_real:
            micro = None if self.max_usd is None else round(self.max_usd * 1_000_000)
            return GateDecision(
                real=False,
                allow_real=self.allow_real,
                max_usd=self.max_usd,
                max_usd_micro=micro,
                max_usd_milli=None if micro is None else micro // 1000,
                allow_source=self.allow_source,
                max_usd_source=self.max_usd_source,
            )
        if not self.allow_real:
            raise RealGateError(
                "real model calls are blocked: set "
                f"{ENV_ALLOW_REAL}={ALLOW_REAL_VALUE} (or pass --allow-real) to allow them, "
                f"and {ENV_MAX_USD}=<USD> (or --max-usd) to cap spend. "
                "For a stub/local endpoint with no spend, declare real = false in the suite."
            )
        if self.max_usd is None:
            raise RealGateError(
                f"real model calls need a spend cap: set {ENV_MAX_USD} (or --max-usd), "
                "for example 0.05. Without a cap a suite can run up an unbounded bill."
            )
        if self.max_usd <= 0:
            raise RealGateError(
                f"{ENV_MAX_USD} must be greater than 0 (got {self.max_usd}); "
                "a zero cap would block every match after the first call."
            )
        micro = round(self.max_usd * 1_000_000)
        return GateDecision(
            real=True,
            allow_real=True,
            max_usd=self.max_usd,
            max_usd_micro=micro,
            max_usd_milli=micro // 1000,
            allow_source=self.allow_source,
            max_usd_source=self.max_usd_source,
        )


class BudgetExhausted(RuntimeError):
    """스위트 예산이 다음 매치를 시작할 수 없다. `n`은 실제로 돈 매치 수로 남는다."""

    def __init__(self, *, spent_micro: int, limit_micro: int, projected_micro: int) -> None:
        super().__init__(
            f"suite budget exhausted: spent {spent_micro / 1_000_000:.6f} USD of "
            f"{limit_micro / 1_000_000:.6f} USD; next match was projected at "
            f"{projected_micro / 1_000_000:.6f} USD"
        )
        self.spent_micro = spent_micro
        self.limit_micro = limit_micro
        self.projected_micro = projected_micro


class BudgetSummary(BaseModel):
    """리포트에 남는 예산 결산. 초과(`overrun`)와 조기 중단(`stopped_early`)은 다르다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    limit_usd: float | None = None
    spent_usd: float = 0.0
    remaining_usd: float | None = None
    overrun: bool = False
    stopped_early: bool = False
    note: str | None = None


class SuiteBudget:
    """스위트 전체 지출을 **마이크로 USD 정수**로 센다. 상한이 없으면 세기만 한다(SD-7)."""

    def __init__(self, limit_micro: int | None) -> None:
        self._limit = limit_micro
        self._spent = 0
        self._stopped_early = False

    @property
    def limit_micro(self) -> int | None:
        return self._limit

    @property
    def spent_micro(self) -> int:
        return self._spent

    @property
    def overrun(self) -> bool:
        return self._limit is not None and self._spent > self._limit

    @property
    def remaining_micro(self) -> int | None:
        if self._limit is None:
            return None
        return max(0, self._limit - self._spent)

    @property
    def stopped_early(self) -> bool:
        return self._stopped_early

    def mark_stopped(self) -> None:
        self._stopped_early = True

    def assert_can_start(self, *, projected_micro: int = 0) -> None:
        """다음 매치를 시작해도 되는가. 직전 매치 비용을 투영해 상한을 넘길 것 같으면 멈춘다."""
        if self._limit is None:
            return
        if self._spent >= self._limit or self._spent + projected_micro > self._limit:
            raise BudgetExhausted(
                spent_micro=self._spent, limit_micro=self._limit, projected_micro=projected_micro
            )

    def charge(self, cost_micro: int) -> None:
        self._spent += max(0, cost_micro)

    def summary(self) -> BudgetSummary:
        return BudgetSummary(
            limit_usd=None if self._limit is None else round(self._limit / 1_000_000, 6),
            spent_usd=round(self._spent / 1_000_000, 6),
            remaining_usd=(
                None if self._limit is None else round((self.remaining_micro or 0) / 1_000_000, 6)
            ),
            overrun=self.overrun,
            stopped_early=self._stopped_early or self.overrun,
            note=(
                "stopped before the next match: measured spend reached the cap — n counts only "
                "the matches that actually ran (AGENTS §6.3)"
                if self._stopped_early or self.overrun
                else None
            ),
        )


class GateStatus(BaseModel):
    """CLI·리포트가 함께 쓰는 게이트 결과 묶음."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    decision: GateDecision
    budget: BudgetSummary
    prices_configured: bool = Field(default=False)
