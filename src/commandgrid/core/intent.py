from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .ids import IntentId, ObjectiveId, Sector, Side, Tick


class ObjectiveDirective(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    objective_id: ObjectiveId
    weight: int = Field(default=3, ge=1, le=5)
    hold_ticks: int = Field(default=600, ge=0, le=6000)
    note: str = Field(default="", max_length=120)


class CommanderIntent(BaseModel):
    """임무형 지휘(Commander's Intent). 통신 두절 시 부대장 AI의 최후 기준선."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    intent_id: IntentId
    side: Side
    issued_at_tick: Tick
    valid_until_tick: Tick
    main_effort: Sector
    objectives: tuple[ObjectiveDirective, ...]
    msr_priority: Literal["LOW", "NORMAL", "HIGH"] = "HIGH"
    air_priority: Literal["CAP", "CAS", "ISR", "SEAD"] = "ISR"
    constraints: tuple[str, ...] = ()
    fallback_policy: str = Field(min_length=10, max_length=240)
    authority: Literal["LLM", "HUMAN", "BOT"] = "BOT"

    @model_validator(mode="after")
    def _check(self) -> CommanderIntent:
        if self.valid_until_tick <= self.issued_at_tick:
            raise ValueError("valid_until_tick must be after issued_at_tick")
        if not self.objectives:
            raise ValueError("intent needs at least one objective directive")
        return self

    @property
    def objective_ids(self) -> tuple[str, ...]:
        return tuple(o.objective_id for o in self.objectives)


DEFAULT_FALLBACK = (
    "통신이 끊기면 현재 점령 구역을 사수하고, 계곡 도로 단독 돌파는 하지 않는다. "
    "보급로가 복구되면 상급 의도(main_effort) 방향으로 재개한다."
)
