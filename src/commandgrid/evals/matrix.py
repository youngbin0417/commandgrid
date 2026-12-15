"""Evals 스위트 정의 — 시나리오·시드·매치업·인간 트랙·예산 (SPEC §8.1).

한 스위트는 "같은 조건에서 누가 더 나은가"를 말하기 위한 실행 목록이다. 매치업 하나가
두 에이전트(`rulebot`, `llm[:MODEL][@BASE_URL]`)를 붙이고, 스위트는 그 매치업을 여러 시드에
**진영을 바꿔 가며**(`swap`) 돌린다 — 그래야 지형·선공 편향이 실력 차이로 둔갑하지 않는다.

`evals/*.toml`의 모양:

```toml
[suite]
id = "smoke"
seeds = "7-11"          # 또는 [7, 8, 9]
ticks = 6000
swap = true
evidence = "T0"

[[matchup]]
name = "rb-vs-rb"
blue = "rulebot"
red = "rulebot"
```
"""

from __future__ import annotations

import re
import tomllib
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..core.ids import Side
from ..harness.runner import parse_agent_selector

RULEBOT: str = "rulebot"
Evidence = Literal["T0", "T2"]
HumanTrack = Literal["none", "scripted"]
#: SPEC §8.1 기본 시드 수 n = 20.
DEFAULT_SEEDS: tuple[int, ...] = tuple(range(7, 27))
DEFAULT_TICKS: int = 27_000


def slug(text: str, *, limit: int = 24) -> str:
    """파일·ID에 쓸 소문자 슬러그. `llm:model-a` → `llm-model-a`."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return (cleaned or "x")[:limit].strip("-") or "x"


def parse_seeds(text: str) -> tuple[int, ...]:
    """`"7-26"`, `"7,8,9"`, `"7"`을 시드 튜플로. 겹치면 정렬·중복 제거한다."""
    seeds: list[int] = []
    for chunk in text.split(","):
        part = chunk.strip()
        if not part:
            continue
        if "-" in part:
            low_text, _, high_text = part.partition("-")
            low, high = int(low_text), int(high_text)
            if high < low:
                raise ValueError(f"bad seed range {part!r}: high < low")
            seeds.extend(range(low, high + 1))
        else:
            seeds.append(int(part))
    if not seeds:
        raise ValueError("no seeds given")
    return tuple(sorted(set(seeds)))


def agent_label(selector: str) -> str:
    """리포트에 쓰는 에이전트 이름. 엔드포인트는 떼어 낸다 — 경로는 남기지 않는다(N-13).

    `llm:model@https://host/v1` → `llm:model`
    """
    text = selector.strip().replace(" ", "")
    return text.partition("@")[0] or RULEBOT


def needs_real_agent(selector: str) -> bool:
    """이 선택자가 실제 모델 엔드포인트를 부르는가(룰봇은 아니다)."""
    return selector.strip().lower() != RULEBOT


class SuiteBudgetSpec(BaseModel):
    """스위트 예산 — 상한과 단가. 단가가 0이면 비용 계상이 0이라 USD 상한을 강제할 수 없다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_usd: float | None = Field(default=None, ge=0)
    max_calls_per_side: int | None = Field(default=None, ge=1)
    #: 매치 하나의 진영 상한(선택). 없으면 남은 스위트 예산에서 계산한다.
    max_cost_usd_per_side: float | None = Field(default=None, ge=0)
    #: 단가의 권위 단위는 마이크로 USD(1e-6 / 1k 토큰)다(SD-7).
    price_usd_micro_per_1k_in: int | None = Field(default=None, ge=0)
    price_usd_micro_per_1k_out: int | None = Field(default=None, ge=0)
    price_usd_micro_per_1k_in_cached: int | None = Field(default=None, ge=0)
    #: deprecated — 마이크로 단가가 없을 때 쓰는 밀리 단가.
    price_usd_milli_per_1k_in: int = Field(default=0, ge=0)
    price_usd_milli_per_1k_out: int = Field(default=0, ge=0)
    price_usd_milli_per_1k_in_cached: int | None = Field(default=None, ge=0)

    @property
    def prices_configured(self) -> bool:
        return (
            (self.price_usd_micro_per_1k_in or 0) > 0
            or (self.price_usd_micro_per_1k_out or 0) > 0
            or self.price_usd_milli_per_1k_in > 0
            or self.price_usd_milli_per_1k_out > 0
        )


class MatchupSpec(BaseModel):
    """매치업 하나 — A와 B, 그리고 (선택) 인간 트랙."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str = Field(min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_.:@+-]+$")
    blue: str = RULEBOT
    red: str = RULEBOT
    #: `scripted`는 결정론적 파일럿(테스트용 인간 대역)이다. 실제 사람이 아니다.
    human: HumanTrack = "none"
    human_side: Side = "BLUE"
    human_at_ticks: tuple[int, ...] = (60,)
    #: None이면 스위트 기본값을 따른다.
    swap: bool | None = None

    @property
    def needs_real(self) -> bool:
        return needs_real_agent(self.blue) or needs_real_agent(self.red)

    def agent_for(self, side: Side) -> str:
        return self.blue if side == "BLUE" else self.red


class SuiteSpec(BaseModel):
    """한 번의 `cg eval run`이 도는 모든 것."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str = Field(default="suite", min_length=1, max_length=48, pattern=r"^[A-Za-z0-9_.-]+$")
    scenario: str = "sc-east-coast-01"
    seeds: tuple[int, ...] = DEFAULT_SEEDS
    ticks: int = Field(default=DEFAULT_TICKS, ge=1)
    #: None이면 시나리오 기본값(6000). 짧은 게이트는 상륙 국면을 압축한다.
    beachhead_ticks: int | None = Field(default=None, ge=0)
    swap: bool = True
    record: bool = True
    #: None이면 LLM 유무로 정한다(룰봇 0=가속, LLM 1=실시간).
    speed: float | None = Field(default=None, ge=0, le=8)
    pacing_ms: int = Field(default=100, ge=1, le=1000)
    #: LLM 어댑터의 응답 데드라인(ms). 비우면 역할 기본값(§3.6). 실측은 모델이 느려 늘린다.
    timeout_ms: int | None = Field(default=None, ge=100, le=120_000)
    #: `T2`는 실 모델 + 게이트 통과일 때만 주장할 수 있다(AGENTS §6.1).
    evidence: Evidence | None = None
    #: None이면 LLM 선택자가 있을 때 실측으로 본다. 스텁 엔드포인트 테스트는 false로 낮춘다.
    real: bool | None = None
    budget: SuiteBudgetSpec = Field(default_factory=SuiteBudgetSpec)
    matchups: tuple[MatchupSpec, ...] = ()
    #: 라운드로빈 토너먼트 참가자. 모든 짝을 양 좌석으로 붙인다.
    tournament: tuple[str, ...] = ()

    @property
    def needs_real(self) -> bool:
        return any(matchup.needs_real for matchup in self.expanded_matchups())

    @property
    def is_real(self) -> bool:
        return self.needs_real if self.real is None else self.real

    @property
    def resolved_evidence(self) -> Evidence:
        if self.evidence is not None:
            return self.evidence
        return "T2" if (self.is_real and self.needs_real) else "T0"

    @property
    def resolved_speed(self) -> float:
        if self.speed is not None:
            return self.speed
        return 1.0 if self.needs_real else 0.0

    def expanded_matchups(self) -> tuple[MatchupSpec, ...]:
        """선언된 매치업 + 토너먼트 짝. 이름이 겹치면 선언된 것을 남긴다."""
        matchups: list[MatchupSpec] = list(self.matchups)
        names = {matchup.name for matchup in matchups}
        agents = list(dict.fromkeys(self.tournament))
        for index, first in enumerate(agents):
            for second in agents[index + 1 :]:
                name = f"{slug(first, limit=18)}-vs-{slug(second, limit=18)}"
                if name in names:
                    continue
                names.add(name)
                matchups.append(MatchupSpec(name=name, blue=first, red=second))
        return tuple(matchups)

    def seats_for(self, matchup: MatchupSpec) -> tuple[Side, ...]:
        """A가 앉을 좌석들. 스왑이면 양쪽, 아니면 BLUE만."""
        swap = self.swap if matchup.swap is None else matchup.swap
        return ("BLUE", "RED") if swap else ("BLUE",)

    def match_id_for(self, matchup: MatchupSpec, seed: int, a_side: Side) -> str:
        """아티팩트 경로가 되는 매치 ID. 패턴 `^m-[a-z0-9-]{3,32}$`를 지킨다."""
        seat = "b" if a_side == "BLUE" else "r"
        prefix = f"m-{seed:02d}-"
        suffix = f"-{seat}"
        limit = 32 - len(prefix) - len(suffix)
        return f"{prefix}{slug(matchup.name, limit=limit)}{suffix}"

    def validate_for_run(self) -> None:
        """실행 전 계약 검사. 잘못된 스위트는 매치를 한 판도 돌리기 전에 거부한다."""
        matchups = self.expanded_matchups()
        if not matchups:
            raise ValueError("suite has no matchups: declare [[matchup]] or [suite] tournament")
        for matchup in matchups:
            parse_agent_selector(matchup.blue)
            parse_agent_selector(matchup.red)
        if self.evidence == "T2" and not (self.is_real and self.needs_real):
            raise ValueError(
                "evidence 'T2' needs a real model run: [T2] is measured with real LLM calls, "
                "never with rulebot or a stub endpoint (AGENTS §6.1, N-15)"
            )
        if self.pacing_ms < 1:
            raise ValueError("pacing_ms must be >= 1")
        if self.resolved_speed == 0 and self.needs_real:
            raise ValueError(
                "speed = 0 (accelerated) cannot run LLM adapters: deadlines are counted in "
                "ticks, so every observation would time out. Use speed >= 1."
            )

    def validate_for_real(self) -> None:
        """실 모델을 부르기 직전의 검사 — 게이트를 통과한 뒤에 부른다.

        단가가 0이면 `cost_usd_micro`가 0으로 남아 `CG_MAX_USD` 상한이 아무것도 막지 못한다.
        """
        if self.is_real and self.needs_real and not self.budget.prices_configured:
            raise ValueError(
                "real runs need a price card: set [budget] price_usd_micro_per_1k_in/out > 0 "
                "(1e-6 USD per 1k tokens), otherwise cost_usd_micro stays 0 and CG_MAX_USD "
                "cannot be enforced"
            )

    @classmethod
    def from_toml(cls, path: Path) -> SuiteSpec:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_mapping(data)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> SuiteSpec:
        suite: Mapping[str, Any] = data.get("suite", {})
        raw_matchups: Sequence[Mapping[str, Any]] = data.get("matchup", ())
        seeds = suite.get("seeds", DEFAULT_SEEDS)
        tournament = suite.get("tournament", ())
        return cls(
            id=str(suite.get("id", "suite")),
            scenario=str(suite.get("scenario", "sc-east-coast-01")),
            seeds=parse_seeds(seeds) if isinstance(seeds, str) else tuple(int(s) for s in seeds),
            ticks=int(suite.get("ticks", DEFAULT_TICKS)),
            beachhead_ticks=suite.get("beachhead_ticks"),
            swap=bool(suite.get("swap", True)),
            record=bool(suite.get("record", True)),
            speed=suite.get("speed"),
            pacing_ms=int(suite.get("pacing_ms", 100)),
            timeout_ms=suite.get("timeout_ms"),
            evidence=suite.get("evidence"),
            real=suite.get("real"),
            budget=SuiteBudgetSpec.model_validate(data.get("budget", {})),
            matchups=tuple(
                MatchupSpec.model_validate(
                    {
                        **dict(raw),
                        "human_at_ticks": tuple(raw.get("human_at_ticks", (60,))),
                    }
                )
                for raw in raw_matchups
            ),
            tournament=tuple(str(agent) for agent in tournament),
        )
