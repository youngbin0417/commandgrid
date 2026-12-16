"""매치 런타임 — 클록·스케줄·라우팅·예산·아티팩트를 묶는 하네스.

여기에는 **규칙이 없다.** 검증·전달·집행은 `core`가 하고, 하네스는 순서를 정하고 기록한다.
엔진은 어댑터를 기다리지 않는다(D-5). `inline` 모드는 룰봇처럼 틱보다 빠른 어댑터를
그 틱에 그대로 돌려 결정론을 지키고, `threaded` 모드는 원격 어댑터를 스레드에 던지고
데드라인을 넘긴 결과를 버린다.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from ..agents import OpenAICompatibleAdapter, RuleBotAdapter
from ..agents.league.router import TIER_ORDER, Tier
from ..agents.llm import LLMSettings
from ..core.agents import AgentAdapter, AgentQuota, AsyncAgentAdapter, BudgetUsage
from ..core.ids import PROTOCOL_VERSION, TICK_MS, Side, UnitId
from ..core.orders import Order, parse_order, target_unit_id
from ..core.snapshot import FogOfWarSnapshot, Role, build_snapshot
from ..core.tick import step
from ..core.units import HumanLock
from ..core.world import HASH_CONTRACT_VERSION, WorldState
from ..scenarios import build_beachhead_scenario, build_ridge_defense_scenario
from .approval import (
    APPROVAL_SCHEMA,
    COA_SCHEMA,
    REJECT_REASONS,
    ApprovalQueue,
    ApprovalSpec,
    OperatorAction,
)
from .artifacts import HASH_INTERVAL_TICKS, ArtifactStore, render_report
from .budget import SIDES, BudgetTracker, PriceCard
from .clock import MAX_SPEED, TickClock
from .credit import (
    RECORD_SCHEMA,
    WARMUP_TICKS,
    WINDOW_LONG_TICKS,
    WINDOW_SHORT_TICKS,
    CreditBook,
    DecisionInput,
    DecisionRecord,
)
from .prompt_budget import PROMPT_CAP_TOKENS
from .prompt_budget import aggregate as aggregate_prompt_tokens
from .router import DeliveryQueue, OrderRouter, RoutedOrder
from .routing import ROUTING_SCHEMA, RouteInput, RouteRecord, RoutingLedger
from .scheduler import AgentScheduler, AgentSlot, Decision, SchedulerMode
from .seat import (
    DEFAULT_SEAT_MODE,
    SeatMode,
    SeatSpec,
    c2_seat,
    scheduled_calls,
    seats_for,
)
from .tier import (
    RoutingSpec,
    TierSpec,
    build_tier_binding,
    tier_deadline_ms,
    tier_env_names,
)

SCENARIOS: dict[str, Callable[..., WorldState]] = {
    "sc-east-coast-01": build_beachhead_scenario,
    "sc-ridge-defense-01": build_ridge_defense_scenario,
}
#: SPEC §3.6 기본 cadence — 레거시 3좌석 대조군의 값이다. 기본 좌석(c2)의 cadence는
#: `harness/seat.py`가 소유한다(50틱, 설계 §4.9).
DEFAULT_CADENCES: dict[Role, int] = {"COMMANDER": 150, "BATTALION": 30, "SORTIE": 50}
#: SPEC §3.6 응답 데드라인(ms). 설정이 없을 때 LLM 타임아웃 기본값이다.
DEFAULT_DEADLINES_MS: dict[Role, int] = {"COMMANDER": 4000, "BATTALION": 1500, "SORTIE": 1500}
#: 모델 엔드포인트를 읽을 환경변수의 **이름**만 둔다. URL·키·제공자 이름은 코드에 없다
#: (D-4, N-13). 선택자는 `rulebot` 또는 `llm[:MODEL][@BASE_URL]` 하나뿐이다 — 제공자별 분기는
#: 없다. OpenAI 호환이면 무엇이든 같은 코드로 부른다.
DEFAULT_BASE_URL_ENV: str = "CG_LLM_BASE_URL"
DEFAULT_API_KEY_ENV: str = "CG_LLM_API_KEY"
DEFAULT_MODEL_ENV: str = "CG_LLM_MODEL"
#: 엔드포인트에 더 보낼 요청 필드(JSON 객체). 키가 아니라 **호출 형태**다 — 값은 환경에만 있다.
EXTRA_BODY_ENV: str = "CG_LLM_EXTRA_BODY"
#: OpenAI SDK가 이미 읽는 이름들 — 있으면 마지막 폴백으로 쓴다.
FALLBACK_BASE_URL_ENVS: tuple[str, ...] = ("OPENAI_BASE_URL",)
FALLBACK_API_KEY_ENVS: tuple[str, ...] = ("OPENAI_API_KEY",)
#: 진영별 분리 이름. `CG_BLUE_LLM_BASE_URL`처럼 진영 접두사가 붙는다.
SIDE_ENV_TEMPLATE: str = "CG_{side}_LLM_{kind}"
BLUE: Side = "BLUE"
RED: Side = "RED"
#: 인간 명령 자동 만료(H-6): 30초 = 300틱.
HUMAN_ORDER_TICKS: int = 300
SCENE_LIMIT: int = 6
#: 틱이 끝난 뒤 호출되는 훅. Evals의 인간 트랙(스크립트 파일럿)이 같은 경로로 개입한다.
TickHook = Callable[["MatchRunner"], None]
SCENE_KINDS = frozenset(
    {
        "LOSS",
        "COMMS_SEVERED",
        "COMMS_RESTORED",
        "MSR_INTERDICTED",
        "MSR_RESTORED",
        "PHASE_CHANGED",
        "OBJECTIVE_CHANGED",
        "HUMAN_OVERRIDE",
    }
)


class MatchConfigError(ValueError):
    """설정으로는 이 매치를 만들 수 없다(모델 없음, 키 없음, 가속 모드에 LLM …)."""


class MatchStateError(RuntimeError):
    """이미 끝난 매치에 명령을 넣는 등, 상태상 허용되지 않는 요청."""


class AgentSpec(BaseModel):
    """어댑터 설정. 모델·호스트 이름만 담고 키는 절대 담지 않는다(N-13).

    OpenAI 호환이면 `adapter = "llm"` + `model` + (`base_url` 또는 `base_url_env`)만 바꾸면
    된다(D-4).
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    adapter: Literal["rulebot", "llm"] = "rulebot"
    model: str | None = None
    #: 엔드포인트를 직접 줄 때(로컬 서버). 매니페스트에는 호스트만 남는다.
    base_url: str | None = None
    #: 엔드포인트를 환경변수에서 읽을 때. **이름만** 담는다.
    base_url_env: str | None = None
    api_key_env: str | None = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int | None = Field(default=None, ge=64, le=8192)
    timeout_ms: int | None = Field(default=None, ge=100, le=120_000)
    structured_mode: Literal["json_object", "none"] | None = None
    #: 정적 prefix에 들어가는 시나리오 브리핑(영어). 경기 중 불변이다(§3.7).
    scenario_brief: str | None = Field(default=None, max_length=2000)
    seed: int | None = None
    cadence_ticks: int | None = Field(default=None, ge=1)
    #: 좌석 스펙 오버라이드(K-4). None이면 역할 기본값(`_role_orders`·`max_orders_for`·150/10)을
    #: 그대로 쓴다 — P4-0에서는 기본 동작 변경 0. 단일 C2 좌석은 P4-2에서 이 경로를 쓴다.
    allowed_orders: tuple[str, ...] | None = Field(default=None, max_length=11)
    max_orders: int | None = Field(default=None, ge=1, le=12)
    valid_ticks: int | None = Field(default=None, ge=1, le=600)


DEFAULT_COMMANDER = AgentSpec()
DEFAULT_BATTALION = AgentSpec()


class SideSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    commander: AgentSpec = DEFAULT_COMMANDER
    battalion: AgentSpec = DEFAULT_BATTALION
    #: 티어별 모델·호출 스펙(부록 A `[tier.fast]`). 비우면 진영 설정과 환경변수 이름 규격
    #: (`CG_{SIDE}_{FAST|DEEP}_LLM_*`)을 쓴다 — 모델 이름은 코드가 아니라 설정이 고른다(D-4).
    tiers: dict[str, TierSpec] = Field(default_factory=dict)
    human_override: bool = True


class BudgetSpec(BaseModel):
    """기본은 전부 무제한(None)이다. 상한은 설정으로만 켠다(D-7)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_calls_per_side: int | None = Field(default=None, ge=1)
    max_tokens_in_per_side: int | None = Field(default=None, ge=1)
    max_tokens_out_per_side: int | None = Field(default=None, ge=1)
    #: SPEC §9 표기(USD). 내부는 **마이크로 USD 정수**(1e-6)로 다룬다(SD-7).
    max_cost_usd_per_side: float | None = Field(default=None, ge=0)
    #: 단가의 권위 단위는 마이크로(1e-6 USD / 1k 토큰)다. $0.14/M = 140 µUSD/1k.
    price_usd_micro_per_1k_in: int | None = Field(default=None, ge=0)
    price_usd_micro_per_1k_out: int | None = Field(default=None, ge=0)
    #: prompt caching으로 맞힌 입력 토큰의 단가. 비우면 일반 입력 단가를 쓴다.
    price_usd_micro_per_1k_in_cached: int | None = Field(default=None, ge=0)
    #: deprecated — 마이크로 단가가 없을 때만 쓰는 밀리 단가(1/1000 USD / 1k).
    price_usd_milli_per_1k_in: int = Field(default=0, ge=0)
    price_usd_milli_per_1k_out: int = Field(default=0, ge=0)
    price_usd_milli_per_1k_in_cached: int | None = Field(default=None, ge=0)

    def quotas(self) -> dict[Side, AgentQuota]:
        cost_micro = (
            None
            if self.max_cost_usd_per_side is None
            else round(self.max_cost_usd_per_side * 1_000_000)
        )
        quota = AgentQuota(
            max_calls=self.max_calls_per_side,
            max_tokens_in=self.max_tokens_in_per_side,
            max_tokens_out=self.max_tokens_out_per_side,
            max_cost_usd_micro=cost_micro,
        )
        return {side: quota for side in SIDES}

    def price(self) -> PriceCard:
        return PriceCard(
            usd_micro_per_1k_in=self.price_usd_micro_per_1k_in,
            usd_micro_per_1k_out=self.price_usd_micro_per_1k_out,
            usd_micro_per_1k_in_cached=self.price_usd_micro_per_1k_in_cached,
            usd_milli_per_1k_in=self.price_usd_milli_per_1k_in,
            usd_milli_per_1k_out=self.price_usd_milli_per_1k_out,
            usd_milli_per_1k_in_cached=self.price_usd_milli_per_1k_in_cached,
        )


class ServerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)
    state_hz: int = Field(default=1, ge=1, le=10)
    delta_hz: int = Field(default=10, ge=1, le=20)


def _default_sides() -> dict[Side, SideSpec]:
    return {side: SideSpec() for side in SIDES}


class MatchConfig(BaseModel):
    """매치 하나의 설정 (SPEC §9 `match.toml`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    match_id: str | None = None
    scenario: str = "sc-east-coast-01"
    seed: int = Field(default=7, ge=0)
    time_limit_ticks: int = Field(default=27_000, ge=1)
    beachhead_ticks: int = Field(default=6_000, ge=0)
    record: bool = True
    speed: float = Field(default=1.0, ge=0, le=MAX_SPEED)
    #: 틱 하나를 벽시계로 몇 ms에 돌릴지(시뮬레이션 100 ms와 별개). 테스트는 1 ms를 쓴다.
    pacing_ms: int = Field(default=TICK_MS, ge=1, le=1000)
    scheduler_mode: SchedulerMode = "inline"
    #: 좌석 모드(N-27). 기본은 진영당 하나의 C2 좌석이고, `legacy`는 3좌석 **옵트인 대조군**이다.
    seat_mode: SeatMode = DEFAULT_SEAT_MODE
    #: 프롬프트 하드 상한(§7.1). 2,200이 계약이고, 설정으로는 **낮출 수만 있다**(G-1) —
    #: 상한을 올려 초과를 통과시키는 길은 없다(N-26).
    prompt_cap_tokens: int = Field(default=PROMPT_CAP_TOKENS, ge=1, le=PROMPT_CAP_TOKENS)
    #: 모멘트 라우팅(설계 §8, P4-4). 기본은 켜짐이고 첫 경기의 사전은 보수적이다(§8.4).
    routing: RoutingSpec = Field(default_factory=RoutingSpec)
    #: COA·승인(설계 §4.3·§4.4, P4-6). 기본은 A-2 — 고영향만 사전 승인(DQ-10).
    approval: ApprovalSpec = Field(default_factory=ApprovalSpec)
    sides: dict[Side, SideSpec] = Field(default_factory=_default_sides)
    budget: BudgetSpec = Field(default_factory=BudgetSpec)
    server: ServerSpec = Field(default_factory=ServerSpec)

    @classmethod
    def from_toml(cls, path: Path) -> MatchConfig:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_mapping(data)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> MatchConfig:
        match: Mapping[str, Any] = data.get("match", {})
        side_data: Mapping[str, Any] = data.get("side", {})
        sides = {side: SideSpec.model_validate(side_data.get(side.lower(), {})) for side in SIDES}
        return cls(
            match_id=match.get("match_id"),
            scenario=match.get("scenario", "sc-east-coast-01"),
            seed=match.get("seed", 7),
            time_limit_ticks=match.get("time_limit_ticks", 27_000),
            beachhead_ticks=match.get("beachhead_ticks", 6_000),
            record=match.get("record", True),
            speed=match.get("speed", 1.0),
            pacing_ms=match.get("pacing_ms", TICK_MS),
            scheduler_mode=match.get("scheduler_mode", "inline"),
            seat_mode=match.get("seat_mode", DEFAULT_SEAT_MODE),
            prompt_cap_tokens=match.get("prompt_cap_tokens", PROMPT_CAP_TOKENS),
            routing=RoutingSpec.model_validate(data.get("routing", {})),
            approval=ApprovalSpec.model_validate(data.get("approval", {})),
            sides=sides,
            budget=BudgetSpec.model_validate(data.get("budget", {})),
            server=ServerSpec.model_validate(data.get("server", {})),
        )

    def resolved_match_id(self, fallback: str | None = None) -> str:
        if fallback is not None:
            return fallback
        if self.match_id is not None:
            return self.match_id
        return default_match_id(self.scenario, self.seed)

    def to_world(self, match_id: str | None = None) -> WorldState:
        factory = SCENARIOS.get(self.scenario)
        if factory is None:
            raise ValueError(f"unknown scenario: {self.scenario!r}")
        world = factory(seed=self.seed)
        return world.model_copy(
            update={
                "match_id": self.resolved_match_id(match_id),
                "time_limit_ticks": self.time_limit_ticks,
                "beachhead_ticks": self.beachhead_ticks,
            }
        )


def default_match_id(scenario: str, seed: int) -> str:
    return f"m-s{seed}-{scenario.removeprefix('sc-')}"


def percentile(values: Sequence[int | float], q: float) -> float:
    """백분위(선형 보간). 값이 없으면 0.0 — 호출자가 빈 표본을 따로 다룬다."""
    if not values:
        return 0.0
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * min(100.0, max(0.0, q)) / 100.0
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    fraction = position - low
    return ordered[low] + (ordered[high] - ordered[low]) * fraction


def _uses_llm(config: MatchConfig) -> bool:
    return any(
        spec.commander.adapter == "llm" or spec.battalion.adapter == "llm"
        for spec in config.sides.values()
    )


def _usage_summary(usage: BudgetUsage) -> dict[str, Any]:
    """진영별 모델 소비 요약 (`metrics.json`의 `llm`). 비용은 마이크로 USD가 권위 값이다."""
    return {
        "calls": usage.calls,
        "tokens_in": usage.tokens_in,
        "tokens_out": usage.tokens_out,
        "cached_tokens_in": usage.cached_tokens_in,
        "cache_hit_ratio": (
            round(usage.cached_tokens_in / usage.tokens_in, 4) if usage.tokens_in else 0.0
        ),
        "latency_ms_avg": (round(usage.latency_ms_total / usage.calls, 1) if usage.calls else 0.0),
        "cost_usd_micro": usage.cost_usd_micro,
        "cost_usd_milli": usage.cost_usd_milli,
        "orders_dropped": usage.orders_dropped,
        "retries": usage.retries,
    }


def build_agent(
    side: Side,
    spec: AgentSpec,
    *,
    role: Role,
    default_timeout_ms: int | None = None,
    tier: Tier | None = None,
) -> AgentAdapter | AsyncAgentAdapter:
    """설정 → 어댑터. `rulebot`은 0토큰, `llm`은 OpenAI 호환 엔드포인트다(D-4).

    `default_timeout_ms`는 좌석 데드라인이다 — 단일 C2 좌석은 2,000 ms(§4.10)를 넘기지 않는다.
    설정이 `timeout_ms`를 명시했으면 그 값이 이긴다(좌석 데드라인 이하만 허용된다).

    `tier`가 있으면 모델·엔드포인트 이름 조회가 **티어 이름을 먼저** 본다(P4-4):
    `CG_BLUE_FAST_LLM_MODEL` → `CG_BLUE_LLM_MODEL` → `CG_LLM_MODEL` 순이다(부록 A).
    """
    if spec.adapter == "rulebot":
        suffix = "" if tier is None else f"-{tier}"
        return RuleBotAdapter(side, agent_id=f"rulebot-{side.lower()}-{role.lower()}{suffix}")
    base_url = _llm_base_url(spec, side=side, tier=tier)
    model = _llm_model(spec, side=side, tier=tier)
    timeout_ms = DEFAULT_DEADLINES_MS[role] if default_timeout_ms is None else default_timeout_ms
    return OpenAICompatibleAdapter(
        _llm_settings(
            spec, role=role, base_url=base_url, model=model, default_timeout_ms=timeout_ms
        ),
        side=side,
        role=role,
        api_key=_llm_api_key(spec, base_url=base_url, side=side, tier=tier),
        agent_id=_agent_id(side, role, model, tier=tier),
    )


def agent_spec_for(side_spec: SideSpec, seat: SeatSpec) -> AgentSpec:
    """이 좌석에 꽂을 어댑터 설정.

    C2 좌석은 진영의 `commander` 설정을 쓴다(`battalion` 설정은 c2 모드에서 쓰이지 않는다).
    레거시 대조군은 역할대로 `commander`·`battalion`을 쓰고, SORTIE는 사령관 어댑터를 재사용한다
    (P4-2 이전과 같은 구성 — 대조군이 달라지면 비교가 아니다).
    """
    if seat.role == "BATTALION":
        return side_spec.battalion
    return side_spec.commander


def merge_tier_spec(
    base: AgentSpec, tier_spec: TierSpec | None, *, side: Side, tier: Tier
) -> AgentSpec:
    """진영 설정 + 티어 스펙(부록 A `[tier.fast]`). 명시한 필드만 덮는다.

    `model_env`는 **이름**이고 값은 환경변수에서 읽는다(N-13). 이름이 있는데 값이 비었으면 설정
    오류다 — 조용히 다른 모델로 보내면 비용·지연이 다른 판이 된다.
    """
    if tier_spec is None:
        return base
    updates: dict[str, Any] = {}
    for name in (
        "base_url_env",
        "api_key_env",
        "max_output_tokens",
        "temperature",
        "timeout_ms",
        "structured_mode",
    ):
        value = getattr(tier_spec, name)
        if value is not None:
            updates[name] = value
    if tier_spec.model:
        updates["model"] = tier_spec.model
    elif tier_spec.model_env:
        value = os.environ.get(tier_spec.model_env)
        if not value:
            raise MatchConfigError(
                f"missing model for tier {tier!r}: set {tier_spec.model_env} in the environment "
                f"(see .env.example; model names are configuration, D-4)"
            )
        updates["model"] = value
    return base.model_copy(update=updates)


def _llm_settings(
    spec: AgentSpec,
    *,
    role: Role,
    base_url: str | None,
    model: str,
    default_timeout_ms: int | None = None,
) -> LLMSettings:
    return LLMSettings(
        model=model,
        base_url=base_url,
        temperature=0.2 if spec.temperature is None else spec.temperature,
        max_output_tokens=700 if spec.max_output_tokens is None else spec.max_output_tokens,
        timeout_ms=(
            DEFAULT_DEADLINES_MS[role] if default_timeout_ms is None else default_timeout_ms
        )
        if spec.timeout_ms is None
        else spec.timeout_ms,
        structured_mode=spec.structured_mode or "json_object",
        scenario_brief=spec.scenario_brief or "",
        seed=spec.seed,
        extra_body=_extra_body(),
    )


def _extra_body() -> Mapping[str, Any]:
    """`CG_LLM_EXTRA_BODY` — 엔드포인트에 더 보낼 요청 필드(JSON 객체, D-4).

    모델이 추론(reasoning)을 기본으로 켜 두면 짧은 데드라인(2,000 ms)을 넘기는 일이 생긴다.
    그럴 때 바꾸는 것은 코드가 아니라 **배포 설정**이다. 값은 환경에만 있고 로그·매니페스트에
    남기지 않는다 — 무엇을 보냈는지는 이름만 기록한다.
    """
    raw = os.environ.get(EXTRA_BODY_ENV)
    if not raw or not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise MatchConfigError(
            f"{EXTRA_BODY_ENV} must be a JSON object of extra request fields (got invalid JSON)"
        ) from exc
    if not isinstance(parsed, dict):
        raise MatchConfigError(f"{EXTRA_BODY_ENV} must be a JSON object of extra request fields")
    return {str(key): value for key, value in parsed.items()}


def side_env_names(side: Side, kind: str) -> str:
    """진영별 환경변수 이름. `kind`는 `BASE_URL` | `API_KEY` | `MODEL`."""
    return SIDE_ENV_TEMPLATE.format(side=side.upper(), kind=kind)


def base_url_env_names(side: Side, tier: Tier | None = None) -> tuple[str, ...]:
    """엔드포인트를 찾을 환경변수 이름을 우선순위대로. 값이 아니라 **이름**이다.

    `tier`가 있으면 `CG_BLUE_FAST_LLM_BASE_URL`이 진영 공통 이름보다 먼저다(부록 A).
    """
    tier_names = () if tier is None else (tier_env_names(side, tier, "BASE_URL"),)
    return (
        *tier_names,
        side_env_names(side, "BASE_URL"),
        DEFAULT_BASE_URL_ENV,
        *FALLBACK_BASE_URL_ENVS,
    )


def api_key_env_names(side: Side, tier: Tier | None = None) -> tuple[str, ...]:
    tier_names = () if tier is None else (tier_env_names(side, tier, "API_KEY"),)
    return (
        *tier_names,
        side_env_names(side, "API_KEY"),
        DEFAULT_API_KEY_ENV,
        *FALLBACK_API_KEY_ENVS,
    )


def model_env_names(side: Side, tier: Tier | None = None) -> tuple[str, ...]:
    tier_names = () if tier is None else (tier_env_names(side, tier, "MODEL"),)
    return (*tier_names, side_env_names(side, "MODEL"), DEFAULT_MODEL_ENV)


def _first_env(names: tuple[str, ...]) -> tuple[str, str] | None:
    for name in names:
        value = os.environ.get(name)
        if value:
            return name, value
    return None


def _llm_base_url(spec: AgentSpec, *, side: Side, tier: Tier | None = None) -> str | None:
    """명시 URL > 지정한 환경변수 > 진영별 이름 > 공통 이름 > OpenAI 기본 이름 순.

    `base_url_env`를 지정했는데 그 변수가 비었으면 **설정 오류**다 - 조용히 다른 엔드포인트로
    보내면 401만 쌓이고 원인은 안 보인다. 없으면 SDK 기본 엔드포인트를 쓴다.
    """
    if spec.base_url:
        return spec.base_url
    if spec.base_url_env:
        value = os.environ.get(spec.base_url_env)
        if not value:
            raise MatchConfigError(
                f"missing base URL for the llm adapter: set {spec.base_url_env} "
                "in the environment (see .env.example)"
            )
        return value
    found = _first_env(base_url_env_names(side, tier))
    return None if found is None else found[1]


def _llm_api_key(
    spec: AgentSpec, *, base_url: str | None, side: Side, tier: Tier | None = None
) -> str:
    """키는 환경변수에서만 읽는다.

    엔드포인트를 직접 지정했으면(로컬 서버) 키가 없어도 된다 - 그런 서버는 보통 인증을 쓰지
    않는다. 기본 엔드포인트를 쓰는 경우에만 키를 요구하고, 어떤 환경변수 **이름**을 채워야
    하는지 알려 준다(값은 절대 기록하지 않는다).
    """
    names = (spec.api_key_env,) if spec.api_key_env else api_key_env_names(side, tier)
    found = _first_env(names)
    if found is not None:
        return found[1]
    if base_url is not None:
        return "local-endpoint"
    raise MatchConfigError(
        "missing API key for the llm adapter: set one of "
        f"{', '.join(names)} in the environment (see .env.example; "
        "values are never written to config or artifacts)"
    )


def _llm_model(spec: AgentSpec, *, side: Side, tier: Tier | None = None) -> str:
    """모델 이름은 선택자 > 설정 > 티어별 > 진영별 > 공통 환경변수 순(부록 A)."""
    if spec.model:
        return spec.model
    found = _first_env(model_env_names(side, tier))
    if found is not None:
        return found[1]
    raise MatchConfigError(
        "adapter 'llm' needs a model: pass `llm:MODEL`, set model in the config, or set "
        f"one of {', '.join(model_env_names(side))} in the environment"
    )


def _agent_id(side: Side, role: Role, model: str, *, tier: Tier | None = None) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-") or "model"
    tag = "" if tier is None else f"-{tier}"
    agent_id = f"llm-{side.lower()}-{role.lower()}{tag}-{slug}"
    return agent_id[:40].rstrip("-")


def parse_agent_selector(text: str) -> AgentSpec:
    """CLI·API 선택자 → `AgentSpec`. **제공자 이름은 받지 않는다**(D-4).

    - `rulebot` → 룰봇
    - `llm` → LLM. 모델·엔드포인트·키는 환경변수에서 온다(`CG_LLM_MODEL`,
      `CG_LLM_BASE_URL`, `CG_LLM_API_KEY`, 진영별 `CG_BLUE_LLM_*`/`CG_RED_LLM_*`)
    - `llm:MODEL` → 모델만 직접 고른다(엔드포인트는 위와 같다)
    - `llm:MODEL@BASE_URL` → 엔드포인트까지 직접 준다(모델에 `:`가 있어도 되도록 첫 `:`만 본다)
    """
    raw = text.strip()
    if not raw:
        raise ValueError("empty agent selector")
    if raw == "rulebot":
        return AgentSpec(adapter="rulebot")
    selector, _, base_url = raw.partition("@")
    head, sep, model = selector.partition(":")
    if head.strip().lower() != "llm":
        raise ValueError(
            f"bad agent selector {text!r}: use 'rulebot', 'llm', 'llm:MODEL' "
            "or 'llm:MODEL@BASE_URL' (no provider names — the endpoint is configuration)"
        )
    if sep and not model.strip():
        raise ValueError(f"bad agent selector {text!r}: 'llm:' needs a model after the colon")
    return AgentSpec(
        adapter="llm",
        model=model.strip() or None,
        base_url=base_url.strip() or None,
    )


def merge_agent_spec(current: AgentSpec, selector: str) -> AgentSpec:
    """선택자로 바꾸되 cadence처럼 선택자가 말하지 않은 값은 유지한다."""
    parsed = parse_agent_selector(selector)
    if parsed.adapter == "rulebot":
        return AgentSpec(cadence_ticks=current.cadence_ticks)
    updates = parsed.model_dump(exclude_none=True)
    updates["cadence_ticks"] = current.cadence_ticks
    if parsed.base_url is not None:
        updates["base_url_env"] = None
    return current.model_copy(update=updates)


def apply_agent_selectors(
    config: MatchConfig, *, blue: str | None = None, red: str | None = None
) -> MatchConfig:
    """진영 전체(사령관·부대장)를 선택자로 바꾼다. `POST /matches`와 CLI가 같이 쓴다."""
    sides: dict[Side, SideSpec] = dict(config.sides)
    for side, selector in ((BLUE, blue), (RED, red)):
        if selector is None:
            continue
        spec = sides[side]
        sides[side] = spec.model_copy(
            update={
                "commander": merge_agent_spec(spec.commander, selector),
                "battalion": merge_agent_spec(spec.battalion, selector),
            }
        )
    return config.model_copy(update={"sides": sides})


@dataclass(frozen=True)
class MatchResult:
    match_id: str
    scenario_id: str
    seed: int
    ticks: int
    phase: str
    winner: Side | None
    score: dict[str, int]
    alive: dict[str, int]
    state_hash: str
    end_reason: str
    stopped: bool
    duration_wall_seconds: float
    artifacts: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "scenario_id": self.scenario_id,
            "seed": self.seed,
            "protocol_version": PROTOCOL_VERSION,
            "ticks": self.ticks,
            "phase": self.phase,
            "winner": self.winner,
            "score": self.score,
            "alive": self.alive,
            "state_hash": self.state_hash,
            "end_reason": self.end_reason,
            "stopped": self.stopped,
            "duration_wall_seconds": self.duration_wall_seconds,
            "artifacts": self.artifacts,
        }


class MatchRunner:
    """매치 하나를 틱 단위로 전진시키고, 끝나면 아티팩트를 남긴다."""

    def __init__(
        self,
        config: MatchConfig,
        *,
        world: WorldState | None = None,
        artifacts_root: Path | None = None,
        clock: TickClock | None = None,
        router: OrderRouter | None = None,
        tracker: BudgetTracker | None = None,
        artifacts: ArtifactStore | None = None,
    ) -> None:
        self.config = config
        self.world = world if world is not None else config.to_world()
        self.clock = clock or TickClock(tick_ms=config.pacing_ms, speed=config.speed)
        self.router = router or OrderRouter()
        self.tracker = tracker or BudgetTracker(config.budget.quotas(), price=config.budget.price())
        #: 승인 큐·COA 장부(P4-6) — 스케줄러의 게이트와 같은 객체를 본다.
        self._approval = ApprovalQueue(config.approval, match_id=self.world.match_id)
        #: LLM은 틱보다 느리다. 인라인으로 돌리면 엔진이 기다리게 되므로 threaded로 올린다(N-19).
        self.scheduler_mode: SchedulerMode = (
            "threaded"
            if config.scheduler_mode == "inline" and _uses_llm(config)
            else config.scheduler_mode
        )
        if _uses_llm(config) and config.speed == 0:
            # 가속 모드는 틱 간격이 0이라 데드라인이 벽시계에서 사라진다. 그러면 모든
            # 관측이 조용히 TIMEOUT이 되어 "LLM이 한 번도 못 낸 매치"가 된다 — 모의 성공의
            # 반대쪽 함정이다. 대신 빨리 실패하고 knobs를 알려 준다(§6.3).
            raise MatchConfigError(
                "accelerated mode (speed = 0) cannot run LLM adapters: agent deadlines are "
                "counted in ticks, so every observation would time out. Use speed >= 1 with a "
                "small pacing_ms (for example --pacing-ms 20) and --ticks to bound the run."
            )
        self._scheduler = AgentScheduler(
            self._build_slots(),
            mode=self.scheduler_mode,
            tracker=self.tracker,
            prompt_cap_tokens=config.prompt_cap_tokens,
            approval=self._approval,
        )
        self._artifacts: ArtifactStore | None = None
        if config.record:
            self._artifacts = artifacts or ArtifactStore(
                artifacts_root or Path("runs"), self.world.match_id
            )
            self._artifacts.create()
            self._artifacts.write_manifest(self._manifest())
            # 리플레이 자기완결(H-5): 그 교전이 쓴 카탈로그 **원문**을 함께 남긴다.
            self._artifacts.write_ontology(self.world.ontology.canonical_json())

        self._human = DeliveryQueue()
        self._lock = threading.RLock()
        self._paused = threading.Event()
        self._stop = threading.Event()
        self._started_wall = time.monotonic()
        self._finished = False
        self._stopped = False
        self._last_result: MatchResult | None = None

        self._accepted = 0
        self._by_reason: dict[str, int] = {}
        #: 진영별 수락·거부(#28) — 게이트가 후보 진영만 보고 앵커에 희석되지 않게 한다.
        self._accepted_by_side: dict[Side, int] = {side: 0 for side in SIDES}
        self._rejected_by_side: dict[Side, int] = {side: 0 for side in SIDES}
        #: 폴백 결정이 낸 명령 — `order_validity`의 분자·분모에서 뺀다(§4.11, 모의 성공 금지).
        self._fallback_orders_by_side: dict[Side, int] = {side: 0 for side in SIDES}
        self._decisions: dict[str, int] = {}
        self._decision_latency: dict[Side, list[int]] = {side: [] for side in SIDES}
        self._human_orders = 0
        self._approval_orders = 0
        self._overrides = 0
        self._comms_events = 0
        self._hash_entries: list[tuple[int, str]] = []
        self._scenes: list[dict[str, Any]] = []
        #: 결정 단위 신용 장부(설계 §9) — 틱 시야·결정·창을 받아 `credit.{SIDE}.jsonl`을 낸다.
        #: `record=False`에도 계속 돈다: `metrics.credit`은 아티팩트와 무관한 지표다.
        self._credit = CreditBook(self.world.match_id)
        #: 라우팅 장부(설계 §8.6, P4-4) — 결정마다 한 행. `routing.jsonl`·`metrics.routing`을 낸다.
        self._routing = RoutingLedger(self.world.match_id)

    # ---------- 실행 ----------

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    @property
    def artifacts(self) -> ArtifactStore | None:
        return self._artifacts

    @property
    def lock(self) -> threading.RLock:
        """서버 스레드가 세계를 읽을 때 잡는 잠금."""
        return self._lock

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def set_speed(self, speed: float) -> None:
        self.clock.set_speed(speed)

    def request_stop(self) -> None:
        self._stop.set()

    def advance(self) -> None:
        """한 틱 전진. 클록은 여기서 기다리지 않는다."""
        with self._lock:
            if self._finished or self.world.phase == "ENDED":
                return
            world = self.world
            tick = world.tick
            # 창을 열 수 있게 **판정 틱의 시야**를 먼저 남긴다(지연이 신용에 섞이지 않게, §9.3).
            self._credit.observe(world)
            # 승인 만료(P4-6) — 만료 틱이 지난 보류 항을 닫고, 승인된 항을 집행 대기열에 넣는다.
            self._approval.expire(tick)
            approval_orders = self._approval.drain(tick)
            self._approval_orders += len(approval_orders)
            decisions: tuple[Decision, ...] = (
                *self._scheduler.collect(tick),
                *self._scheduler.trigger(world),
            )
            for decision in decisions:
                self._decisions[decision.status] = self._decisions.get(decision.status, 0) + 1
                self._decision_latency[decision.side].append(decision.latency_ms)
            result = self.router.route(
                world,
                decisions=decisions,
                human_orders=self._human.drain(tick),
                approval_orders=approval_orders,
            )
            if result.locks != world.human_locks:
                world = world.model_copy(update={"human_locks": result.locks})
                self._log_locks(tick, result.locks)
                self.world = world
            #: 폴백 결정이 낸 명령은 `order_validity`에서 뺀다(§4.11) — 결정 조인 키로 가린다.
            fallback_keys = {
                (decision.side, decision.decision_seq)
                for decision in decisions
                if decision.fallback and decision.decision_seq is not None
            }
            for routed in result.routed:
                self._account(
                    routed,
                    fallback=routed.decision_side is not None
                    and (routed.decision_side, routed.decision_seq) in fallback_keys,
                )
                self._log_order(tick, routed)
            self._record_decisions(tick, decisions, result.routed)
            world = step(world, result.accepted)
            self.world = world
            self._record_events(tick)
            if world.tick % HASH_INTERVAL_TICKS == 0:
                self._hash_entries.append((world.tick, world.state_hash()))
            if world.phase == "ENDED":
                self.finish()

    def run(self, *, max_ticks: int | None = None, on_tick: TickHook | None = None) -> MatchResult:
        """클록에 맞춰 끝까지(또는 `max_ticks`까지) 돈다. 일시정지·종료를 존중한다.

        `on_tick`은 틱 하나를 전진시킨 뒤 불린다. Evals의 스크립트 파일럿이 이 훅으로
        `submit_human_order`를 부르므로, 인간 개입은 서버가 쓰는 것과 같은 경로를 지난다.
        """
        self.clock.start()
        while True:
            if self._stop.is_set():
                self._stopped = True
                break
            if self._finished or self.world.phase == "ENDED":
                break
            if max_ticks is not None and self.world.tick >= max_ticks:
                break
            if self._paused.is_set():
                time.sleep(0.01)
                continue
            self.advance()
            if on_tick is not None:
                on_tick(self)
            if self.clock.interval_s() > 0:
                self.clock.wait_next()
        return self.finish()

    def finish(self) -> MatchResult:
        """결과·지표·리포트를 확정한다. 여러 번 불러도 한 번만 쓴다."""
        with self._lock:
            if self._last_result is not None:
                return self._last_result
            world = self.world
            # 마지막 틱의 시야까지 남기고 창을 닫는다 — 절단을 숨기지 않는다(§9.3).
            self._credit.observe(world)
            self._credit.finalize()
            # 남은 보류 항은 만료로 닫는다 — 감사 행 수와 보류 수가 맞아떨어져야 한다(§4.5).
            self._approval.close(world.tick)
            alive = {
                "BLUE": sum(1 for u in world.units if u.side == "BLUE" and u.alive),
                "RED": sum(1 for u in world.units if u.side == "RED" and u.alive),
            }
            stopped = self._stopped or self._stop.is_set()
            result = MatchResult(
                match_id=world.match_id,
                scenario_id=world.scenario_id,
                seed=world.seed,
                ticks=world.tick,
                phase=world.phase,
                winner=world.winner,
                score={"BLUE": world.score("BLUE"), "RED": world.score("RED")},
                alive=alive,
                state_hash=world.state_hash(),
                end_reason=self._end_reason(alive, stopped=stopped),
                stopped=stopped,
                duration_wall_seconds=round(time.monotonic() - self._started_wall, 3),
                artifacts=str(self._artifacts.root) if self._artifacts is not None else None,
            )
            self._finished = True
            if self._artifacts is not None:
                for side in SIDES:
                    self._artifacts.write_credit(side, self._credit.jsonl(side))
                    self._artifacts.write_coa(side, self._approval.coa_jsonl(side))
                self._artifacts.write_operator(self._approval.operator_jsonl())
                if self.config.routing.enabled:
                    self._artifacts.write_routing(self._routing.jsonl())
                metrics = self.metrics()
                self._artifacts.write_hashes(
                    self._hash_entries,
                    final_tick=world.tick,
                    final_hash=result.state_hash,
                    hash_contract_version=HASH_CONTRACT_VERSION,
                    ontology_hash=world.ontology_hash,
                    bake_hash=world.bake_hash,
                    bake_version=world.ontology_bake_version,
                )
                self._artifacts.write_result(result.as_dict())
                self._artifacts.write_metrics(metrics)
                self._artifacts.write_report(
                    render_report(
                        manifest=self._manifest(),
                        result=result.as_dict(),
                        metrics=metrics,
                        scenes=self._scenes,
                    )
                )
            self._scheduler.close()
            self._last_result = result
            return result

    # ---------- 입력(인간 지휘관) ----------

    def submit_human_order(self, *, side: Side, payload: Mapping[str, Any]) -> dict[str, Any]:
        """인간 명령 접수(H-1~H-6). 접수 판정을 즉시 돌려주고, 실제 집행은 엔진이 다시 판정한다."""
        with self._lock:
            world = self.world
            if world.phase == "ENDED" or self._finished:
                raise MatchStateError("match already ended")
            tick = world.tick
            prepared = prepare_human_order(
                world, side=side, payload=payload, sequence=self._human_orders
            )
            verdict = self.router.validate_one(world, prepared)
            self._human_orders += 1
            if not verdict.accepted:
                self._by_reason[verdict.reason] = self._by_reason.get(verdict.reason, 0) + 1
                self._rejected_by_side[side] += 1
                self._log_order(
                    tick,
                    RoutedOrder(order=prepared, verdict=verdict, source="human"),
                )
                return {
                    "status": verdict.status,
                    "reason": verdict.reason,
                    "detail": verdict.detail,
                    "order_id": prepared.order_id,
                    "tick": tick,
                }
            unit_id = target_unit_id(prepared)
            if unit_id is not None:
                locks = self.router.claim(world, side=side, unit_id=unit_id)
                world = world.model_copy(update={"human_locks": locks})
                self._log_locks(tick, locks)
                self.world = world
            due_tick = tick + max(1, verdict.deliver_ticks)
            self._human.push(prepared, due_tick=due_tick)
            return {
                "status": verdict.status,
                "reason": verdict.reason,
                "detail": verdict.detail,
                "order_id": prepared.order_id,
                "tick": tick,
                "due_tick": due_tick,
                "deliver_ticks": verdict.deliver_ticks,
            }

    def claim_override(self, *, side: Side, unit_id: UnitId) -> dict[str, Any]:
        with self._lock:
            if self._finished or self.world.phase == "ENDED":
                raise MatchStateError("match already ended")
            locks = self.router.claim(self.world, side=side, unit_id=unit_id)
            self.world = self.world.model_copy(update={"human_locks": locks})
            self._log_locks(self.world.tick, locks)
            self._overrides += 1
            lock = next(lock for lock in locks if lock.unit_id == unit_id)
            return {
                "unit_id": unit_id,
                "tick": self.world.tick,
                "since_tick": lock.since_tick,
                "until_tick": lock.until_tick,
            }

    def release_override(self, *, unit_id: UnitId) -> dict[str, Any]:
        with self._lock:
            locks = self.router.release(self.world, unit_id=unit_id)
            self.world = self.world.model_copy(update={"human_locks": locks})
            self._log_locks(self.world.tick, locks)
            return {"unit_id": unit_id, "tick": self.world.tick, "released": True}

    # ---------- 승인 큐 (오퍼레이터) ----------

    def approval_state(self, side: Side | None = None) -> dict[str, Any]:
        """`GET /matches/{id}/coa` — 최신 COA와 보류 큐(설계 §4.8 ②·③).

        `side`를 주면 그 진영의 것만 돌려준다 — `fog` 관점의 격리(I-6)는 호출자가 지킨다.
        """
        with self._lock:
            sides: tuple[Side, ...] = (side,) if side is not None else SIDES
            return {
                "match_id": self.world.match_id,
                "tick": self.world.tick,
                "policy": self._approval.policy,
                "timeout_ticks": self._approval.spec.timeout_ticks,
                "queue": [
                    item
                    for item in self._approval.pending_view()
                    if side is None or item["side"] == side
                ],
                "latest": {
                    str(candidate): self._approval.latest_coa(candidate) for candidate in sides
                },
                "summary": self._approval.summary(),
                #: 한 진영만 센 요약 — `fog` 콘솔이 상대의 승인 수치·다이제스트를 보지 않게(I-6).
                "side_summary": None if side is None else self._approval.side_summary(side),
            }

    def resolve_approval(
        self,
        *,
        side: Side,
        coa_id: str,
        action: str,
        indexes: Sequence[int] | None = None,
        reject_reason: str | None = None,
    ) -> dict[str, Any]:
        """승인·기각·수정(§4.5). 승인된 항은 **다음 틱**의 명령 대기열에 들어간다(결정론).

        만료된 COA를 승인하려 하면 `KeyError`다 — `EXPIRED` 검사는 큐가 한다.
        """
        if action not in ("approve", "reject", "modify"):
            raise ValueError(f"unknown approval action: {action!r}")
        if reject_reason is not None and reject_reason not in REJECT_REASONS:
            raise ValueError(f"unknown reject reason: {reject_reason!r}")
        with self._lock:
            if self._finished or self.world.phase == "ENDED":
                raise MatchStateError("match already ended")
            return self._approval.resolve(
                side=side,
                coa_id=coa_id,
                action=cast("OperatorAction", action),
                tick=self.world.tick,
                indexes=indexes,
                reject_reason=reject_reason,
            )

    # ---------- 콘솔 조회 (P4-9, 읽기 전용) ----------

    def coa_rows(self, side: Side) -> tuple[dict[str, Any], ...]:
        """`coa.{SIDE}.jsonl`에 쓸 COA 행 — 콘솔 ②와 MOE 근거 충실도의 재료."""
        with self._lock:
            return self._approval.coa_rows(side)

    def routing_rows(self, side: Side | None = None) -> tuple[RouteRecord, ...]:
        """라우팅 장부의 행 — 콘솔 ⑤의 결정 단위 기록(`routing.jsonl`와 같은 값)."""
        with self._lock:
            return self._routing.rows(side)

    def credit_rows(self, side: Side | None = None) -> tuple[DecisionRecord, ...]:
        """신용 행 — 교전이 끝나야 채워진다(그 전에는 빈 튜플, 0이 아니다)."""
        with self._lock:
            return self._credit.records(side)

    def snapshot(
        self,
        side: Side,
        role: Role,
        *,
        formation_id: str | None = None,
    ) -> FogOfWarSnapshot:
        """콘솔·인간용 관측. 좌석 모드가 C2면 COMMANDER 관측은 좌석 스펙을 그대로 건다."""
        with self._lock:
            if self.config.seat_mode == "c2" and role == "COMMANDER":
                return c2_seat(side).snapshot(self.world)
            return build_snapshot(self.world, side, role, formation_id=formation_id)

    # ---------- 지표 ----------

    def metrics(self) -> dict[str, Any]:
        with self._lock:
            world = self.world
            rejected = sum(self._by_reason.values())
            dropped = sum(self.tracker.usage(side).orders_dropped for side in SIDES)
            issued = self._accepted + rejected + len(self._human) + dropped
            uptime: dict[str, float] = {}
            orders_by_side: dict[str, dict[str, Any]] = {}
            for side in SIDES:
                route = world.route_of(side)
                elapsed = max(1, world.tick)
                uptime[side] = (
                    0.0 if route is None else round(min(1.0, route.uptime_ticks / elapsed), 4)
                )
                dropped_side = self.tracker.usage(side).orders_dropped
                pending_side = self._human.pending_count(side)
                accepted_side = self._accepted_by_side[side]
                rejected_side = self._rejected_by_side[side]
                issued_side = accepted_side + rejected_side + pending_side + dropped_side
                orders_by_side[side] = {
                    "accepted": accepted_side,
                    "rejected": rejected_side,
                    "dropped_by_adapter": dropped_side,
                    "pending_delivery": pending_side,
                    #: 폴백 명령은 분자·분모에서 뺐다(§4.11) — 기록만 남긴다.
                    "fallback_orders": self._fallback_orders_by_side[side],
                    "issued": issued_side,
                    "order_validity": (
                        round(accepted_side / issued_side, 4) if issued_side else 1.0
                    ),
                }
            return {
                "match_id": world.match_id,
                "scenario_id": world.scenario_id,
                "seed": world.seed,
                "protocol_version": PROTOCOL_VERSION,
                "evidence_layer": "T0",
                "ticks": world.tick,
                "order_validity": round(self._accepted / issued, 4) if issued else 1.0,
                #: 진영별 유효율(#28) — 후보 판정에 앵커 숫자가 섞이지 않게 한다.
                "order_validity_by_side": {
                    side: block["order_validity"] for side, block in orders_by_side.items()
                },
                "orders_by_side": orders_by_side,
                "orders": {
                    "accepted": self._accepted,
                    "rejected": rejected,
                    "dropped_by_adapter": dropped,
                    "pending_delivery": len(self._human),
                    "by_reason": dict(sorted(self._by_reason.items())),
                },
                "msr_uptime": uptime,
                "comms_severing_events": self._comms_events,
                "human": {"orders": self._human_orders, "overrides": self._overrides},
                "decisions": dict(sorted(self._decisions.items())),
                #: 좌석 계약과 실측 호출 수(N-27·설계 §4.9). cadence x 길이가 곧 호출 수다.
                "seats": self.seat_metrics(),
                "fallback": self._scheduler.fallback_summary,
                #: 프롬프트 예산(§7.4) — 호출 수·절삭·초과 계상 + 추정 토큰 분포.
                "prompt_budget": self.prompt_metrics(),
                #: 결정 단위 신용(설계 §9). 교전 중에는 행 수만, 끝나면 §9.8 집계·다이제스트.
                "credit": (
                    self._credit.summary() if self._finished else self._credit.live_summary()
                ),
                #: 모멘트 라우팅(설계 §8.7, P4-4) — 티어 비율·사유·여유·티어별 비용/타임아웃.
                "routing": {**self._routing.summary(), "enabled": self.config.routing.enabled},
                #: COA·승인(설계 §4.4·§4.5, P4-6) — 보류/승인/기각/만료·틱 지연·근거 충실도.
                #: 설계 §12.2의 `moe.approval`과 같은 블록이며 P4-8에서 그쪽으로 옮긴다.
                "approval": self._approval.summary(),
                "decision_latency_ms": {
                    side: {
                        "p50": round(percentile(self._decision_latency[side], 50), 1),
                        "p95": round(percentile(self._decision_latency[side], 95), 1),
                        "samples": len(self._decision_latency[side]),
                    }
                    for side in SIDES
                },
                "llm": {side: _usage_summary(self.tracker.usage(side)) for side in SIDES},
                #: 예산 스냅샷 + 표시용 USD(`cost_usd`). 웹 HUD가 이 값을 그대로 쓴다.
                "budget": [
                    {**usage.model_dump(mode="json"), "cost_usd": usage.cost_usd}
                    for usage in self.tracker.snapshot()
                ],
                "duration_wall_seconds": round(time.monotonic() - self._started_wall, 3),
            }

    # ---------- 내부 ----------

    def prompt_metrics(self) -> dict[str, Any]:
        """`metrics.prompt_budget` — 예산 계상과 추정 토큰 분포(§7.4).

        `skipped`는 **모델을 부르지 않은 관측 수**다(`prompt_over_cap`).
        `order_validity`의 분자·분모에 넣지 않는다 — 부르지 않은 호출을 지킨 것으로 세지 않는다.
        """
        summary = self._scheduler.prompt_telemetry.summary()
        estimates = summary.pop("estimates")
        return {
            **summary,
            "cap_tokens": self.config.prompt_cap_tokens,
            "estimated_tokens": aggregate_prompt_tokens(estimates),
        }

    def seat_metrics(self) -> dict[str, Any]:
        """좌석 계약 + 좌석별 실측 호출 수.

        호출 수는 **좌석 cadence와 교전 길이의 계약**이다(설계 §4.9): 27,000틱·cadence 50이면
        진영당 540, 6,000틱이면 120. 조기 종료(전멸)된 매치는 그 틱 수까지의 값으로 남긴다.
        """
        calls = self._scheduler.calls_by_seat
        agents: list[dict[str, Any]] = []
        per_side: dict[str, int] = {side: 0 for side in SIDES}
        for slot in self._scheduler.slots:
            seat_calls = calls.get(slot.seat_key, 0)
            per_side[slot.side] += seat_calls
            agents.append(
                {
                    "seat_id": slot.seat_id,
                    "side": slot.side,
                    "role": slot.role,
                    "cadence_ticks": slot.cadence_ticks,
                    "deadline_ticks": slot.deadline_ticks,
                    "valid_ticks": slot.valid_ticks,
                    "max_orders": slot.max_orders,
                    "fallback": slot.fallback,
                    "calls": seat_calls,
                    "scheduled_calls": scheduled_calls(self.world.tick, slot.cadence_ticks),
                }
            )
        return {
            "mode": self.config.seat_mode,
            "per_side": len(self._scheduler.slots) // len(SIDES),
            "calls": per_side,
            "agents": agents,
        }

    def _build_slots(self) -> tuple[AgentSlot, ...]:
        """좌석 계획 → 스케줄러 슬롯. 좌석 정의는 `harness/seat.py`가 소유한다(N-27).

        라우팅이 켜져 있으면 좌석마다 **두 티어 어댑터**를 만들고 바인딩을 슬롯에 건다(P4-4).
        티어별 모델 이름은 설정(`side.*.tiers`)이나 환경변수 이름 규격이 고른다 — 코드에 모델
        이름이 없다(D-4). 라우팅이 꺼진 좌석은 한 어댑터로 돌고 `tier="fixed"`로 기록된다.
        """
        slots: list[AgentSlot] = []
        formation_of = {side: self._formation_of(side) for side in SIDES}
        for side in SIDES:
            side_spec = self.config.sides[side]
            for seat in seats_for(side, self.config.seat_mode, formation_id=formation_of[side]):
                spec = agent_spec_for(side_spec, seat)
                if spec.cadence_ticks:
                    seat = seat.with_cadence(spec.cadence_ticks)
                if self.config.routing.enabled:
                    slots.append(self._tiered_slot(side, side_spec, seat, spec))
                    continue
                agent = build_agent(
                    side,
                    spec,
                    role=seat.role,
                    default_timeout_ms=seat.deadline_ms,
                )
                slots.append(seat.to_slot(agent))
        return tuple(slots)

    def _tiered_slot(
        self, side: Side, side_spec: SideSpec, seat: SeatSpec, base_spec: AgentSpec
    ) -> AgentSlot:
        """한 좌석의 `fast`/`deep` 두 어댑터 + 라우팅 계약(사전·비용 추정·타임아웃)."""
        deadline_ms = seat.deadline_ms or DEFAULT_DEADLINES_MS[seat.role]
        specs: dict[Tier, TierSpec] = {
            tier: side_spec.tiers.get(tier) or TierSpec() for tier in TIER_ORDER
        }
        agents: dict[Tier, AgentAdapter | AsyncAgentAdapter] = {}
        for tier in TIER_ORDER:
            tier_agent_spec = merge_tier_spec(
                base_spec, side_spec.tiers.get(tier), side=side, tier=tier
            )
            agents[tier] = build_agent(
                side,
                tier_agent_spec,
                role=seat.role,
                default_timeout_ms=tier_deadline_ms(deadline_ms, side_spec.tiers.get(tier)),
                tier=tier,
            )
        price = self.tracker.price

        def cost_of(tier: Tier, max_output_tokens: int) -> int:
            """호출 1회 추정 비용(µUSD). 프롬프트는 상한(2,200)으로 보수적으로 잡는다(§7.6)."""
            if not price.configured:
                return 0
            return price.cost_micro(
                tokens_in=self.config.prompt_cap_tokens, tokens_out=max_output_tokens
            )

        binding = build_tier_binding(
            agents=agents,
            settings=self.config.routing,
            deadline_ms=deadline_ms,
            specs=specs,
            cost_of=cost_of,
        )
        return replace(seat.to_slot(agents["fast"]), tiers=binding)

    def _formation_of(self, side: Side) -> str | None:
        for formation in self.world.formations:
            if formation.side == side:
                return formation.formation_id
        return None

    def _manifest(self) -> dict[str, Any]:
        world = self.world
        return {
            "match_id": world.match_id,
            "scenario_id": world.scenario_id,
            "seed": world.seed,
            "protocol_version": PROTOCOL_VERSION,
            "time_limit_ticks": world.time_limit_ticks,
            "beachhead_ticks": world.beachhead_ticks,
            "record": self.config.record,
            "speed": self.config.speed,
            "pacing_ticks_ms": self.config.pacing_ms,
            "scheduler_mode": self.scheduler_mode,
            "scheduler_mode_requested": self.config.scheduler_mode,
            "seat_mode": self.config.seat_mode,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "static_context_id": world.static_context_id(),
            "hash_contract_version": HASH_CONTRACT_VERSION,
            "ontology_hash": world.ontology_hash,
            "ontology_bake_hash": world.bake_hash,
            "ontology_bake_version": world.ontology_bake_version,
            #: deprecated 별칭 — `ontology_hash`와 같은 값(기존 도구 호환, H-2).
            "catalog_hash": world.catalog_hash,
            "initial_state_hash": world.state_hash(),
            "agents": [
                {
                    "side": slot.side,
                    "role": slot.role,
                    "seat_id": slot.seat_id,
                    "agent_id": slot.agent_id,
                    "kind": slot.agent.describe().kind,
                    "model": slot.agent.describe().model,
                    "endpoint_host": slot.agent.describe().endpoint_host,
                    "cadence_ticks": slot.cadence_ticks,
                    "deadline_ticks": slot.deadline_ticks,
                    "fallback_seat": slot.fallback,
                    "seat_spec": {
                        "formation_id": slot.formation_id,
                        "allowed_orders": None
                        if slot.allowed_orders is None
                        else list(slot.allowed_orders),
                        "max_orders": slot.max_orders,
                        "valid_ticks": slot.valid_ticks,
                    },
                }
                for slot in self._scheduler.slots
            ],
            "human_override": {side: self.config.sides[side].human_override for side in SIDES},
            "budget": self.config.budget.model_dump(mode="json"),
            #: 결정 단위 신용 계약 — 창·워밍업·행 스키마·진영별 파일(설계 §9.3·§9.6).
            "credit": {
                "schema": RECORD_SCHEMA,
                "window_short_ticks": WINDOW_SHORT_TICKS,
                "window_long_ticks": WINDOW_LONG_TICKS,
                "warmup_ticks": WARMUP_TICKS,
                "files": [f"credit.{side}.jsonl" for side in SIDES],
            },
            #: 모멘트 라우팅 계약 — 정책·임계·사전(경기 시작 동결)·티어별 모델(설계 §8, 부록 A).
            "routing": {
                "schema": ROUTING_SCHEMA,
                "enabled": self.config.routing.enabled,
                "files": ["routing.jsonl"] if self.config.routing.enabled else [],
                "policy": self.config.routing.policy,
                "fixed_tier": self.config.routing.fixed_tier,
                "safety_ms": self.config.routing.safety_ms,
                "min_margin_ms": self.config.routing.min_margin_ms,
                "deep_min_urgency": self.config.routing.deep_min_urgency,
                "escalate_after_timeouts": self.config.routing.escalate_after_timeouts,
                "urgency_weights": self.config.routing.urgency.model_dump(),
                "seats": [
                    {"seat_id": slot.seat_key, **slot.tiers.summary()}
                    for slot in self._scheduler.slots
                    if slot.tiers is not None
                ],
            },
            #: COA·승인 계약 — 정책·트리거·타임아웃·파일(설계 §4.3·§4.4, P4-6).
            "approval": {
                "schema": APPROVAL_SCHEMA,
                "coa_schema": COA_SCHEMA,
                "policy": self.config.approval.policy,
                "enabled": self.config.approval.enabled,
                "timeout_ticks": self.config.approval.timeout_ticks,
                "on_timeout": self.config.approval.on_timeout,
                "triggers": list(self.config.approval.enabled_triggers()),
                "restricted_zones": [[x, y] for x, y in self.config.approval.restricted_zones],
                "reserve_units": list(self.config.approval.reserve_units),
                "files": [
                    *[f"coa.{side}.jsonl" for side in SIDES],
                    "operator.jsonl",
                ],
            },
        }

    def _account(self, routed: RoutedOrder, *, fallback: bool = False) -> None:
        side = routed.order.side
        if fallback:
            self._fallback_orders_by_side[side] += 1
            return
        if routed.verdict.accepted:
            self._accepted += 1
            self._accepted_by_side[side] += 1
            return
        reason = routed.verdict.reason
        self._by_reason[reason] = self._by_reason.get(reason, 0) + 1
        self._rejected_by_side[side] += 1

    def _record_decisions(
        self,
        tick: int,
        decisions: Sequence[Decision],
        routed: Sequence[RoutedOrder],
    ) -> None:
        """결정 1건 = 신용 행 1건. 판정은 `(진영, decision_seq)`로 결정에 되붙인다.

        `SKIPPED`도 행을 남긴다 — **행 수 == 결정 수**가 계약이다(설계 §9.6). 사람 명령은
        결정이 아니므로 어느 행에도 붙지 않는다.
        """
        verdicts: dict[tuple[Side, int], list[RoutedOrder]] = {}
        for item in routed:
            if item.decision_side is None or item.decision_seq is None:
                continue
            verdicts.setdefault((item.decision_side, item.decision_seq), []).append(item)
        for decision in decisions:
            if decision.decision_seq is None:
                continue
            rows = verdicts.get((decision.side, decision.decision_seq), [])
            rejected: dict[str, int] = {}
            for item in rows:
                if not item.verdict.accepted:
                    rejected[item.verdict.reason] = rejected.get(item.verdict.reason, 0) + 1
            accepted = sum(1 for item in rows if item.verdict.accepted)
            order_ids = tuple(item.order.order_id for item in rows)
            seat_id = decision.seat_id or f"{decision.side}:{decision.role}"
            self._credit.record(
                DecisionInput(
                    side=decision.side,
                    seat_id=seat_id,
                    role=str(decision.role),
                    decision_seq=decision.decision_seq,
                    tick=tick,
                    status=decision.status,
                    issued=len(decision.orders),
                    accepted=accepted,
                    rejected_by_reason=rejected,
                    order_ids=order_ids,
                    prompt_tokens=decision.prompt_tokens,
                    prompt_trims=decision.prompt_trims,
                    prompt_over_cap=decision.prompt_over_cap,
                    tokens_in=decision.tokens_in,
                    tokens_out=decision.tokens_out,
                    cached_tokens_in=decision.cached_tokens_in,
                    cost_usd_micro=decision.cost_usd_micro,
                    fallback=decision.fallback,
                    tier=decision.tier,
                    deadline_margin_ms=(
                        None if decision.plan is None else decision.plan.deadline_margin_ms
                    ),
                    approval_required=decision.approval_required,
                    approval_held=decision.approval_held,
                )
            )
            self._record_route(tick, decision, accepted=accepted, order_ids=order_ids)

    def _record_route(
        self,
        tick: int,
        decision: Decision,
        *,
        accepted: int,
        order_ids: tuple[str, ...],
    ) -> None:
        """결정 1건 → `routing.jsonl` 1행(설계 §8.6). 라우팅이 꺼진 매치는 행이 없다."""
        if not self.config.routing.enabled:
            return
        plan = decision.plan
        # 조인 계약(부록 B): `chosen_tier == "none"`이면 `order_ids`가 비어 있다. 라우터가 부르지
        # 않은 결정의 명령은 **결정론 폴백**이 낸 것이고(`fallback=true`), `orders.jsonl`에만 있다.
        called = decision.tier != "none"
        self._routing.record(
            RouteInput(
                match_id=self.world.match_id,
                side=decision.side,
                seat_id=decision.seat_id or f"{decision.side}:{decision.role}",
                role=str(decision.role),
                decision_seq=decision.decision_seq if decision.decision_seq is not None else -1,
                tick=tick,
                chosen_tier=decision.tier,
                reason="fixed" if plan is None else plan.reason,
                deadline_ms=0 if plan is None else plan.deadline_ms,
                timeout_ms=0 if plan is None else plan.timeout_ms,
                deadline_margin_ms=0 if plan is None else plan.deadline_margin_ms,
                urgency=0 if plan is None else plan.urgency,
                urgency_terms=() if plan is None else plan.urgency_terms,
                prior_p95_ms=0 if plan is None else plan.prior_p95_ms,
                safety_ms=0 if plan is None else plan.safety_ms,
                fallback_tier=None if plan is None else plan.fallback_tier,
                escalated=bool(plan is not None and plan.escalated),
                policy=self.config.routing.policy,
                outcome=decision.status,
                orders=len(decision.orders) if called else 0,
                accepted=accepted if called else 0,
                dropped=decision.orders_dropped,
                retries=decision.retries,
                adapter_latency_ms=decision.latency_ms,
                cost_usd_micro=decision.cost_usd_micro,
                tokens_in=decision.tokens_in,
                tokens_out=decision.tokens_out,
                cached_tokens_in=decision.cached_tokens_in,
                prompt_tokens=decision.prompt_tokens,
                prompt_trims=decision.prompt_trims,
                prompt_over_cap=decision.prompt_over_cap,
                fallback=decision.fallback,
                order_ids=order_ids if called else (),
                coa_id=decision.coa_id,
                coa_actions=decision.coa_actions,
                coa_rationale=decision.coa_rationale,
                coa_risk=decision.coa_risk,
                approval_required=decision.approval_required,
                approval_held=decision.approval_held,
                approval_triggers=decision.approval_triggers,
            )
        )

    def _log_order(self, tick: int, routed: RoutedOrder) -> None:
        if self._artifacts is None:
            return
        self._artifacts.append_order(
            {
                "tick": tick,
                "status": routed.verdict.status,
                "reason": routed.verdict.reason,
                "detail": routed.verdict.detail,
                "source": routed.source,
                "reidentified": routed.reidentified,
                # 결정 → 명령 조인 키(부록 B). 사람 명령은 결정이 없으므로 None이다.
                "decision_side": routed.decision_side,
                "decision_seq": routed.decision_seq,
                "order": routed.order.model_dump(mode="json"),
            }
        )

    def _log_locks(self, tick: int, locks: tuple[HumanLock, ...]) -> None:
        if self._artifacts is None:
            return
        self._artifacts.append_lock(
            {
                "tick": tick,
                "locks": [lock.model_dump(mode="json") for lock in locks],
            }
        )

    def _record_events(self, tick: int) -> None:
        events = [event for event in self.world.events if event.tick == tick]
        if not events:
            return
        for event in events:
            if event.kind == "COMMS_SEVERED":
                self._comms_events += 1
            if event.kind in SCENE_KINDS and len(self._scenes) < SCENE_LIMIT:
                self._scenes.append(
                    {"tick": event.tick, "kind": event.kind, "summary": event.summary}
                )
            if self._artifacts is not None:
                self._artifacts.append_event(event.model_dump(mode="json"))

    def _end_reason(self, alive: Mapping[str, int], *, stopped: bool) -> str:
        world = self.world
        if stopped:
            return "stopped"
        if world.phase != "ENDED":
            return "tick limit"
        if alive["BLUE"] == 0 and alive["RED"] == 0:
            return "mutual annihilation"
        if alive["RED"] == 0:
            return "annihilation"
        if alive["BLUE"] == 0:
            return "annihilation"
        ending = next(
            (e for e in reversed(world.events) if e.kind == "OBJECTIVE_CHANGED"),
            None,
        )
        if ending is not None and "(" in ending.summary and ending.summary.endswith(")"):
            return ending.summary.rsplit("(", 1)[-1].rstrip(")")
        return "score"


def prepare_human_order(
    world: WorldState,
    *,
    side: Side,
    payload: Mapping[str, Any],
    sequence: int = 0,
    expires_ticks: int = HUMAN_ORDER_TICKS,
) -> Order:
    """클라이언트 JSON에 인간 명령 봉투를 채운다(issuer=HUMAN, priority=0, 30초 만료)."""
    data: dict[str, Any] = dict(payload)
    declared = data.get("side", side)
    if declared != side:
        raise ValueError(f"order side {declared!r} does not match request side {side!r}")
    tick = world.tick
    data["side"] = side
    data["issuer"] = "HUMAN"
    data["priority"] = 0
    data["issued_at_tick"] = tick
    data.setdefault("expires_at_tick", tick + expires_ticks)
    data.setdefault("order_id", f"ord-{tick:06d}-{900 + sequence % 100:03d}")
    return parse_order(data)
