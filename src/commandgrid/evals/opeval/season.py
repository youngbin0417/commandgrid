"""시즌 실행 — 참가 편성 x 고정 앵커 x 짝 시드 x rung (설계 §11.1·§11.2·§11.4, P4-8).

시즌 하나는 **같은 조건의 교전 묶음**이다. 조건을 매 교전마다 같게 두고(같은 시나리오·틱 상한·
프롬프트 상한·cadence), 참가자와 앵커만 바꾼다. 그래야 차이가 실력인지 설정인지 구분된다.

- **앵커는 시즌 내내 동결**이다(§11.2). 앵커도 같은 스키마의 번들이고 같은 코드 경로로 돈다.
  세대 승격은 자기 대전이 아니라 **앵커 대비** 임무 성공률로만 판정한다(레드퀸 방지, C-8).
- **짝 시드·진영 스왑**(`swap = true`): 같은 시드를 두 번, 참가자를 BLUE·RED에 한 번씩 앉힌다.
  스왑을 기록만 하고 실제로 앉히지 않으면 같은 판을 두 번 돌린 것이고, 결정론 때문에 두 결과가
  같아 "스왑했다"고 잘못 읽힌다(evals/runner.py의 같은 규칙).
- **진화 시드와 held-out 시드는 분리**한다(§11.1 `seeds` / `holdout`). 진화에 쓴 시드에서 잘한
  것이 일반화의 증거가 아니다(G-5).
- **rung 사다리**: n을 한 번에 키우지 않는다(`5 → 15 → 20`). 예산으로 잘리면 `truncated`이고
  승격하지 않는다(§10.6).
- **모의 성공 금지**(I-10): fixture 모드는 룰봇으로 도는 구조 증거(`[T0]`)다. 표·게이트가 항상
  `provider_mode`를 함께 쓴다.

이 모듈은 교전을 **돌리고 기록만** 한다. 판정(게이트)은 `gate.py`, 표는 `table.py`다.
"""

from __future__ import annotations

import hashlib
import json
import tomllib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final, Literal

from ...core.ids import TICK_MS, Side
from ...harness.credit import WARMUP_TICKS
from ...harness.prompt_budget import PROMPT_CAP_TOKENS
from ...harness.runner import BudgetSpec, MatchConfig, MatchRunner
from ..gate import ENV_MAX_USD, BudgetExhausted, RealGate, SuiteBudget
from ..matrix import parse_seeds, slug
from .bundle import (
    AdapterKind,
    Bundle,
    approval_spec,
    resolve_bundle,
    routing_spec,
    side_spec,
)
from .moe import (
    MoeConfig,
    MoeSampler,
    MoeValues,
    load_moe_config,
    moe_for,
    objective_weight_sum,
    scenario_objective_weights,
)

#: 시즌 파일 스키마 이름.
SEASON_SCHEMA: Final[str] = "season-v1"
#: 게이트가 요구하는 표본 사다리(§10.6 G-6). `season.toml [gate] rungs`로 **낮출 수는 있어도**
#: 계약을 넘겨 표본을 부풀릴 수는 없다 — 낮추면 G-6이 그 사실을 적는다.
CONTRACT_LADDER: Final[tuple[int, ...]] = (5, 15, 20)

#: `season.toml [budget]`이 받는 키 — 단가(µUSD/1k)·진영별 한도. 모르는 키는 설정 오류다.
#: 실측 시즌은 **단가표가 없으면 비용이 0으로 남아** `CG_MAX_USD`를 강제할 수 없다(§6.5).
BUDGET_KEYS: Final[tuple[str, ...]] = (
    "max_calls_per_side",
    "max_tokens_in_per_side",
    "max_tokens_out_per_side",
    "max_cost_usd_per_side",
    "price_usd_micro_per_1k_in",
    "price_usd_micro_per_1k_out",
    "price_usd_micro_per_1k_in_cached",
)

#: 실행 모드. `fixture`는 룰봇으로 도는 구조 증거, `real`은 모델 호출(게이트 통과 필요).
ProviderMode = Literal["fixture", "real"]
#: 시드 묶음 이름 — 표·게이트가 이 철자를 쓴다.
SeedSet = Literal["evol", "holdout"]


class SeasonError(ValueError):
    """시즌 정의·실행이 계약을 어겼다."""


@dataclass(frozen=True)
class Participant:
    """참가자 하나 — 번들 id와 앉는 진영(§11.1 `[[entrant]]`·`[[anchor]]`)."""

    bundle: str
    side: Side
    anchor_id: str | None = None

    @property
    def label(self) -> str:
        return self.anchor_id or self.bundle


@dataclass(frozen=True)
class SeasonSpec:
    """`season.toml`(§11.1) — 시즌의 모든 조건. 값은 전부 정수·문자열이다(결정론)."""

    id: str
    scenario: str
    seeds: tuple[int, ...]
    holdout: tuple[int, ...]
    entrant: Participant
    anchors: tuple[Participant, ...]
    swap: bool = True
    ticks: int = 6_000
    beachhead_ticks: int = 6_000
    max_usd: float | None = None
    prompt_cap_tokens: int = PROMPT_CAP_TOKENS
    #: 시즌의 단일 C2 지휘 주기 — 번들 좌석 값보다 우선한다(#35, 같은 조건의 교전 묶음).
    cadence_ticks: int = 50
    provider_mode: ProviderMode = "fixture"
    record: bool = True
    rungs: tuple[int, ...] = CONTRACT_LADDER
    moe_file: str = ""
    notes: tuple[str, ...] = ()
    #: 틱 하나의 벽시계 ms. 실측은 데드라인을 **틱으로** 판정하므로 `TICK_MS`여야 한다 —
    #: 1ms로 두면 2,000ms 데드라인이 20ms가 되어 모든 호출이 늦는다(§3.6).
    pacing_ms: int = 1
    #: `[budget]` 블록 — 단가표와 진영별 한도. 교전마다 `BudgetSpec`으로 넘긴다.
    budget: Mapping[str, Any] = field(default_factory=dict)

    @property
    def speed(self) -> float:
        """fixture는 가속(0), 실측은 실시간 1배속 — LLM 데드라인이 벽시계에 존재해야 한다."""
        return 0.0 if self.provider_mode == "fixture" else 1.0

    def budget_spec(self) -> BudgetSpec:
        """`[budget]` → 교전 예산. 단가가 없으면 비용은 0으로 남고 상한은 강제되지 않는다."""
        return BudgetSpec(**dict(self.budget)) if self.budget else BudgetSpec()

    @property
    def prices_configured(self) -> bool:
        return self.budget_spec().price().configured

    @property
    def fixture_ladder(self) -> bool:
        """계약 사다리를 그대로 쓰지 않았는가 — G-6이 이 사실을 적는다."""
        return tuple(self.rungs) != CONTRACT_LADDER

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": SEASON_SCHEMA,
            "id": self.id,
            "scenario": self.scenario,
            "seeds": list(self.seeds),
            "holdout": list(self.holdout),
            "entrant": {"bundle": self.entrant.bundle, "side": self.entrant.side},
            "anchors": [
                {"bundle": anchor.bundle, "side": anchor.side, "id": anchor.label}
                for anchor in self.anchors
            ],
            "swap": self.swap,
            "ticks": self.ticks,
            "beachhead_ticks": self.beachhead_ticks,
            "max_usd": self.max_usd,
            "prompt_cap_tokens": self.prompt_cap_tokens,
            "cadence_ticks": self.cadence_ticks,
            "provider_mode": self.provider_mode,
            "record": self.record,
            "rungs": list(self.rungs),
            "moe_file": self.moe_file,
            "notes": list(self.notes),
            "pacing_ms": self.pacing_ms,
            "budget": dict(sorted(self.budget.items())),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> SeasonSpec:
        season: Mapping[str, Any] = data.get("season", data)
        entrant_rows = list(data.get("entrant", []))
        if len(entrant_rows) != 1:
            raise SeasonError(
                f"a season has exactly one [[entrant]] (got {len(entrant_rows)}); "
                "compare bundles with separate seasons"
            )
        entrant = _participant(entrant_rows[0])
        anchors = tuple(_participant(row, fallback_id=True) for row in data.get("anchor", []))
        if not anchors:
            raise SeasonError(
                "a season needs at least one [[anchor]] — promotion is judged against a "
                "frozen anchor (C-8)"
            )
        gate_block: Mapping[str, Any] = data.get("gate", {})
        prompt_cap = int(season.get("prompt_cap_tokens", PROMPT_CAP_TOKENS))
        if prompt_cap > PROMPT_CAP_TOKENS:
            raise SeasonError(
                f"prompt_cap_tokens {prompt_cap} exceeds the contract cap {PROMPT_CAP_TOKENS} "
                "(the cap can only be lowered, N-26)"
            )
        ticks = int(season.get("ticks", 6_000))
        rungs_raw = gate_block.get("rungs")
        rungs = (
            tuple(int(value) for value in rungs_raw)
            if isinstance(rungs_raw, Sequence) and not isinstance(rungs_raw, str)
            else CONTRACT_LADDER
        )
        if not rungs or any(value < 1 for value in rungs):
            raise SeasonError("rung sizes must be positive integers")
        if tuple(sorted(set(rungs))) != tuple(rungs):
            raise SeasonError("rung sizes must be strictly increasing")
        provider_mode = _provider_mode(season.get("provider_mode", "fixture"))
        budget_raw = data.get("budget", {})
        if not isinstance(budget_raw, Mapping):
            raise SeasonError("season [budget] must be a table")
        unknown = sorted(set(budget_raw) - set(BUDGET_KEYS))
        if unknown:
            raise SeasonError(f"unknown season [budget] keys: {', '.join(unknown)}")
        cadence_ticks = int(season.get("cadence_ticks", 50))
        if not 1 <= cadence_ticks <= 600:
            raise SeasonError(f"cadence_ticks must be 1..600 (got {cadence_ticks})")
        pacing_ms = int(season.get("pacing_ms", 1 if provider_mode == "fixture" else TICK_MS))
        if not 1 <= pacing_ms <= 1000:
            raise SeasonError(f"pacing_ms must be 1..1000 (got {pacing_ms})")
        if provider_mode == "real" and pacing_ms != TICK_MS:
            raise SeasonError(
                f"real season requires pacing_ms == {TICK_MS} (got {pacing_ms}): "
                "deadlines are judged in ticks and only exist on the wall clock at TICK_MS"
            )
        return cls(
            id=str(season["id"]),
            scenario=str(season.get("scenario", "sc-east-coast-01")),
            seeds=parse_seeds(str(season["seeds"])),
            holdout=parse_seeds(str(season["holdout"])),
            entrant=entrant,
            anchors=anchors,
            swap=bool(season.get("swap", True)),
            ticks=ticks,
            beachhead_ticks=int(season.get("beachhead_ticks", min(ticks, 6_000))),
            max_usd=(None if season.get("max_usd") is None else float(season["max_usd"])),
            prompt_cap_tokens=prompt_cap,
            cadence_ticks=cadence_ticks,
            provider_mode=provider_mode,
            record=bool(season.get("record", True)),
            rungs=rungs,
            moe_file=str(season.get("moe_file", "")),
            notes=tuple(str(note) for note in season.get("notes", [])),
            pacing_ms=pacing_ms,
            budget={str(key): value for key, value in budget_raw.items()},
        )

    @classmethod
    def from_toml(cls, path: Path | str) -> SeasonSpec:
        file = Path(path)
        if not file.is_file():
            raise SeasonError(f"season file not found: {file}")
        return cls.from_dict(tomllib.loads(file.read_text(encoding="utf-8")))

    def seeds_for(self, seed_set: SeedSet, n: int) -> tuple[int, ...]:
        source = self.seeds if seed_set == "evol" else self.holdout
        if n > len(source):
            raise SeasonError(
                f"rung n={n} needs {n} {seed_set} seeds but the season declares {len(source)}"
            )
        return source[:n]


# ---------------------------------------------------------------------------
# 한 교전의 기록
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class EngagementRow:
    """교전 하나 — 두 참가자의 MOE와 계상. 벽시계 값이 없어 두 번 돌리면 같은 바이트다."""

    match_id: str
    season_id: str
    rung: int
    seed: int
    seed_set: SeedSet
    entrant: str
    entrant_generation: int
    entrant_side: Side
    anchor: str
    anchor_side: Side
    ticks: int
    ended: str
    winner: Side | None
    score: Mapping[str, int]
    entrant_moe: MoeValues
    anchor_moe: MoeValues
    order_validity: float
    #: 앵커 진영의 명령 유효율 — `order_validity`는 **후보 진영** 값이다(#28).
    anchor_order_validity: float
    cost_usd_micro: int
    over_cap_actual: int
    max_prompt_tokens: int
    #: 후보 진영의 집계 대상 결정 수(워밍업·절단 제외)와 그중 폴백 결정 수 — G-12의 입력(#19).
    entrant_decisions: int
    entrant_fallback_decisions: int
    #: 후보 진영이 모델을 부른 횟수와 `no_tier_fits`로 못 부른 횟수 — 기록·검토 플래그용(#19).
    entrant_model_calls: int
    entrant_no_tier_fits: int
    ontology_hash: str
    approval_enabled: bool
    entrant_reject_rate: float | None
    anchor_reject_rate: float | None
    entrant_modify_rate: float | None
    anchor_modify_rate: float | None
    entrant_credit_mean_milli: int | None
    anchor_credit_mean_milli: int | None
    #: 교전이 붙은 앵커·후보 번들의 지문 — 라벨만으로는 어떤 바이트와 붙었는지 알 수 없다(#30).
    anchor_bundle_hash: str = ""
    entrant_bundle_hash: str = ""

    @property
    def entrant_success(self) -> bool:
        return self.entrant_moe.mission_success

    @property
    def anchor_success(self) -> bool:
        return self.anchor_moe.mission_success

    def moe_of(self, side: Side) -> MoeValues:
        return self.entrant_moe if side == self.entrant_side else self.anchor_moe

    @property
    def pair_key(self) -> tuple[int, str]:
        """짝 비교 키 — (시드, 묶음). 스왑한 두 판이 같은 키를 갖는다."""
        return (self.seed, self.seed_set)

    def as_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "season_id": self.season_id,
            "rung": self.rung,
            "seed": self.seed,
            "seed_set": self.seed_set,
            "entrant": self.entrant,
            "entrant_generation": self.entrant_generation,
            "entrant_side": self.entrant_side,
            "anchor": self.anchor,
            "anchor_side": self.anchor_side,
            "ticks": self.ticks,
            "ended": self.ended,
            "winner": self.winner,
            "score": dict(sorted(self.score.items())),
            "entrant_moe": self.entrant_moe.as_dict(),
            "anchor_moe": self.anchor_moe.as_dict(),
            "order_validity": self.order_validity,
            "anchor_order_validity": self.anchor_order_validity,
            "cost_usd_micro": self.cost_usd_micro,
            "over_cap_actual": self.over_cap_actual,
            "max_prompt_tokens": self.max_prompt_tokens,
            "entrant_decisions": self.entrant_decisions,
            "entrant_fallback_decisions": self.entrant_fallback_decisions,
            "entrant_model_calls": self.entrant_model_calls,
            "entrant_no_tier_fits": self.entrant_no_tier_fits,
            "ontology_hash": self.ontology_hash,
            "approval_enabled": self.approval_enabled,
            "entrant_reject_rate": self.entrant_reject_rate,
            "anchor_reject_rate": self.anchor_reject_rate,
            "entrant_modify_rate": self.entrant_modify_rate,
            "anchor_modify_rate": self.anchor_modify_rate,
            "entrant_credit_mean_milli": self.entrant_credit_mean_milli,
            "anchor_credit_mean_milli": self.anchor_credit_mean_milli,
            "anchor_bundle_hash": self.anchor_bundle_hash,
            "entrant_bundle_hash": self.entrant_bundle_hash,
        }


@dataclass(frozen=True)
class SeedStats:
    """한 시드 묶음에서 참가자·앵커의 임무 성공 집계 — 비율 옆에 항상 n을 쓴다."""

    seed_set: SeedSet
    n: int
    entrant_success: int
    anchor_success: int

    @property
    def entrant_rate(self) -> float:
        return round(self.entrant_success / self.n, 4) if self.n else 0.0

    @property
    def anchor_rate(self) -> float:
        return round(self.anchor_success / self.n, 4) if self.n else 0.0

    @property
    def paired_diff_pp(self) -> float:
        """앵커 성공률 - 참가자 성공률(퍼센트포인트). 양수면 참가자가 뒤진다(G-2)."""
        return round((self.anchor_rate - self.entrant_rate) * 100, 2)

    def as_dict(self) -> dict[str, Any]:
        return {
            "seed_set": self.seed_set,
            "n": self.n,
            "entrant_success": self.entrant_success,
            "anchor_success": self.anchor_success,
            "entrant_rate": self.entrant_rate,
            "anchor_rate": self.anchor_rate,
            "paired_diff_pp": self.paired_diff_pp,
        }


@dataclass(frozen=True)
class RungResult:
    """rung 하나의 결과 — 진화 시드·held-out 시드의 교전과 집계."""

    rung: int
    n: int
    rows: tuple[EngagementRow, ...]
    stopped_by_budget: bool = False

    def rows_for(self, seed_set: SeedSet) -> tuple[EngagementRow, ...]:
        return tuple(row for row in self.rows if row.seed_set == seed_set)

    def stats(self, seed_set: SeedSet) -> SeedStats:
        rows = self.rows_for(seed_set)
        return SeedStats(
            seed_set=seed_set,
            n=len(rows),
            entrant_success=sum(1 for row in rows if row.entrant_success),
            anchor_success=sum(1 for row in rows if row.anchor_success),
        )

    @property
    def entrant_moe(self) -> tuple[MoeValues, ...]:
        return tuple(row.entrant_moe for row in self.rows)

    @property
    def anchor_moe(self) -> tuple[MoeValues, ...]:
        return tuple(row.anchor_moe for row in self.rows)

    def as_dict(self) -> dict[str, Any]:
        return {
            "rung": self.rung,
            "n": self.n,
            "matches": len(self.rows),
            "stopped_by_budget": self.stopped_by_budget,
            "evol": self.stats("evol").as_dict(),
            "holdout": self.stats("holdout").as_dict(),
        }


@dataclass(frozen=True)
class SeasonResult:
    """시즌 하나의 결과 — 사다리 전체와 예산 결산."""

    spec: SeasonSpec
    entrant: Bundle
    rungs: tuple[RungResult, ...]
    truncated: bool
    stopped_reason: str | None = None
    budget: Mapping[str, Any] = field(default_factory=dict)
    #: 시즌 시작 시점의 앵커 지문 핀 — 라벨 → `bundle_hash`(#30, C-8 동결).
    anchor_pins: Mapping[str, str] = field(default_factory=dict)

    @property
    def last(self) -> RungResult:
        if not self.rungs:
            raise SeasonError("season has no rung")
        return self.rungs[-1]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": SEASON_SCHEMA,
            "season": self.spec.as_dict(),
            "entrant": self.entrant.as_dict(),
            "rungs": [rung.as_dict() for rung in self.rungs],
            "truncated": self.truncated,
            "stopped_reason": self.stopped_reason,
            "budget": dict(sorted(self.budget.items())),
            "anchor_pins": dict(sorted(self.anchor_pins.items())),
        }


# ---------------------------------------------------------------------------
# 실행
# ---------------------------------------------------------------------------

#: 초기 전력을 세는 단위 — `Unit.strength`는 ‰ 정수다.
STRENGTH_SCALE: Final[int] = 1


#: `match_id` 조각 상한 — `m-` 뒤 32자(`MATCH_ID_PATTERN`) 안에 시즌·세대·마커가 들어가야 한다.
_SEASON_SLUG_LIMIT: Final[int] = 9
_GENERATION_SLUG_LIMIT: Final[int] = 8
#: 슬러그가 잘렸을 때 붙는 식별 해시 길이 — 잘린 이름끼리 겹치지 않게 한다(#21).
_ID_HASH_CHARS: Final[int] = 4


def _match_id(
    season_id: str, seed_set: SeedSet, seed: int, side: Side, tag: str, *, generation: str
) -> str:
    """`m-{season}[-hash]-{generation}-{e|h}{seed}{s|c}{tag}` — 경로로 안전하고 겹치지 않는다(#21).

    시즌 슬러그나 세대 이름이 잘리면 `(season, generation)` 해시를 붙인다 — `s-2026-12-a`와
    `s-2026-12-a-real`이 같은 12자 접두로 겹치던 것을 막는다. 세대를 넣어야 게이트 재실행이
    이전 세대의 교전 아티팩트를 덮어쓰지 않는다(설계 §13.1 O-4).
    """
    marker = f"{'e' if seed_set == 'evol' else 'h'}{seed:02d}{side[:1].lower()}{tag}"
    season_part = slug(season_id, limit=_SEASON_SLUG_LIMIT)
    generation_part = slug(generation, limit=_GENERATION_SLUG_LIMIT)
    if season_part != slug(season_id, limit=1_000) or generation_part != slug(
        generation, limit=1_000
    ):
        digest = hashlib.sha256(f"{season_id}\n{generation}".encode()).hexdigest()
        season_part = f"{season_part}-{digest[:_ID_HASH_CHARS]}"
    return f"m-{season_part}-{generation_part}-{marker}"


class SeasonRunner:
    """시즌 설정 → 교전 실행. 파일 쓰기는 하지 않는다(호출자가 시즌 디렉터리에 쓴다)."""

    def __init__(
        self,
        spec: SeasonSpec,
        *,
        agents_root: Path | str = Path("opeval/agents"),
        runs_root: Path | str = Path("runs/opeval"),
        moe: MoeConfig | None = None,
        env: Mapping[str, str] | None = None,
        gate: RealGate | None = None,
    ) -> None:
        self.spec = spec
        self.agents_root = Path(agents_root)
        self.runs_root = Path(runs_root)
        self.moe = moe or self._moe_config()
        self.gate = gate or RealGate.resolve(env=env)
        self._bundles: dict[str, Bundle] = {}
        self._initial: dict[tuple[str, int], dict[Side, int]] = {}
        self._charge = 0
        #: 직전 짝(두 교전)의 비용 — 다음 교전을 시작해도 되는가의 투영값(§6.3).
        self._last_pair_cost = 0
        #: 시즌 시작 시점의 앵커 지문 핀 — 라벨 → `bundle_hash`(#30).
        self._anchor_pins: dict[str, str] = {}

    # ---------- 준비 ----------

    def _moe_config(self) -> MoeConfig:
        path = (
            Path(self.spec.moe_file)
            if self.spec.moe_file
            else Path("opeval/scenarios") / self.spec.scenario / "moe.toml"
        )
        return load_moe_config(path)

    def anchor_pins(self) -> dict[str, str]:
        """시즌 시작 시점의 앵커 지문 핀 — 앵커 라벨 → `bundle_hash`(#30, C-8).

        앵커는 라벨이 아니라 **바이트**로 동결돼야 한다. 한 번 계산한 핀은 다시 계산하지 않는다 —
        시즌 도중 앵커 번들 파일이 바뀌어도 이 핀이 그 시즌의 기준선이다.
        """
        if not self._anchor_pins:
            self._anchor_pins = {
                anchor.label: self.bundle(anchor.bundle).bundle_hash for anchor in self.spec.anchors
            }
        return dict(self._anchor_pins)

    def bundle(self, bundle_id: str) -> Bundle:
        if bundle_id not in self._bundles:
            self._bundles[bundle_id] = resolve_bundle(self.agents_root, bundle_id)
        return self._bundles[bundle_id]

    def load(self, *, candidate: str | None = None) -> Bundle:
        """참가자 번들 — `candidate`(후보 세대 이름)를 주면 그 세대를 쓴다."""
        if candidate is not None:
            self._bundles[self.spec.entrant.bundle] = resolve_bundle(
                self.agents_root, self.spec.entrant.bundle, candidate
            )
        return self.bundle(self.spec.entrant.bundle)

    # ---------- 한 판 ----------

    def _adapter(self, bundle: Bundle) -> AdapterKind:
        """fixture 모드는 선언과 무관하게 룰봇이다 — 모델을 부르지 않는 구조 증거(I-10)."""
        if self.spec.provider_mode == "fixture":
            return "rulebot"
        return bundle.manifest.adapter

    def config_for(
        self,
        *,
        match_id: str,
        seed: int,
        entrant_side: Side,
        anchor_side: Side,
        anchor: Participant | None = None,
    ) -> MatchConfig:
        entrant = self.bundle(self.spec.entrant.bundle)
        chosen = anchor or self.spec.anchors[0]
        anchor_bundle = self.bundle(chosen.bundle)
        cadence = self.spec.cadence_ticks
        sides = {
            "BLUE": (
                side_spec(entrant, adapter=self._adapter(entrant), cadence_ticks=cadence)
                if entrant_side == "BLUE"
                else side_spec(
                    anchor_bundle, adapter=self._adapter(anchor_bundle), cadence_ticks=cadence
                )
            ),
            "RED": (
                side_spec(entrant, adapter=self._adapter(entrant), cadence_ticks=cadence)
                if entrant_side == "RED"
                else side_spec(
                    anchor_bundle, adapter=self._adapter(anchor_bundle), cadence_ticks=cadence
                )
            ),
        }
        prompt_cap = min(self.spec.prompt_cap_tokens, entrant.manifest.prompt.max_prompt_tokens)
        return MatchConfig(
            match_id=match_id,
            scenario=self.spec.scenario,
            seed=seed,
            time_limit_ticks=self.spec.ticks,
            beachhead_ticks=min(self.spec.ticks, self.spec.beachhead_ticks),
            record=self.spec.record,
            speed=self.spec.speed,
            pacing_ms=self.spec.pacing_ms,
            prompt_cap_tokens=prompt_cap,
            routing=routing_spec(entrant),
            approval=approval_spec(entrant),
            sides=sides,
            budget=self.spec.budget_spec(),
        )

    def _assert_anchor_pinned(self, anchor: Participant) -> Bundle:
        """교전이 **시즌 핀과 같은 앵커 바이트**와 붙는지 확인한다(#30, C-8).

        핀에 없는 앵커나 핀과 다른 해시의 앵커는 교전을 기록하지 않고 멈춘다 — 기준선이 조용히
        이동한 채로 승격 판정이 만들어지지 않게 한다.
        """
        pinned = self.anchor_pins().get(anchor.label)
        if pinned is None:
            raise SeasonError(
                f"anchor {anchor.label!r} is not pinned for season {self.spec.id!r} — every "
                "engagement must be judged against a frozen anchor (C-8)"
            )
        bundle = self.bundle(anchor.bundle)
        if bundle.bundle_hash != pinned:
            raise SeasonError(
                f"anchor {anchor.label!r} changed mid-season: pinned bundle_hash {pinned!r} != "
                f"{bundle.bundle_hash!r} — promotion is judged against a frozen anchor (C-8)"
            )
        return bundle

    def run_match(self, *, seed: int, seed_set: SeedSet, rung: int, tag: str) -> EngagementRow:
        """짝 하나를 돌린다 — 참가자를 BLUE에 앉히고, `swap`이면 RED에도 앉힌다.

        반환은 **진영 스왑 한 번**의 두 교전 중 첫 교전이다. 두 교전 모두 필요하면
        `run_pair`를 쓴다.
        """
        return self.run_pair(seed=seed, seed_set=seed_set, rung=rung, tag=tag)[0]

    def run_pair(
        self,
        *,
        seed: int,
        seed_set: SeedSet,
        rung: int,
        tag: str,
        anchor: Participant | None = None,
    ) -> tuple[EngagementRow, ...]:
        """시드 하나의 짝 — `swap`이면 참가자를 양 진영에 앉힌 두 판."""
        sides: tuple[Side, ...] = (
            (self.spec.entrant.side, _other(self.spec.entrant.side))
            if self.spec.swap
            else (self.spec.entrant.side,)
        )
        rows: list[EngagementRow] = []
        generation = self.bundle(self.spec.entrant.bundle).generation_name
        for index, entrant_side in enumerate(sides):
            anchor_side = _other(entrant_side)
            match_id = _match_id(
                self.spec.id,
                seed_set,
                seed,
                entrant_side,
                f"{tag}{index}",
                generation=generation,
            )
            rows.append(
                self.run_one(
                    match_id=match_id,
                    seed=seed,
                    seed_set=seed_set,
                    rung=rung,
                    entrant_side=entrant_side,
                    anchor_side=anchor_side,
                    anchor=anchor,
                )
            )
        return tuple(rows)

    def run_one(
        self,
        *,
        match_id: str,
        seed: int,
        seed_set: SeedSet,
        rung: int,
        entrant_side: Side,
        anchor_side: Side,
        anchor: Participant | None = None,
    ) -> EngagementRow:
        """교전 하나를 끝까지 돌리고 MOE·계상을 뽑는다."""
        chosen = anchor or self.spec.anchors[0]
        anchor_bundle = self._assert_anchor_pinned(chosen)
        config = self.config_for(
            match_id=match_id,
            seed=seed,
            entrant_side=entrant_side,
            anchor_side=anchor_side,
            anchor=chosen,
        )
        world = config.to_world()
        weights = scenario_objective_weights(world)
        weight_sum = objective_weight_sum(weights.values())
        self.moe.validate_against(weights)
        initial = {
            side: sum(unit.strength for unit in world.units if unit.side == side)
            for side in ("BLUE", "RED")
        }
        sampler = MoeSampler()
        runner = MatchRunner(config, world=world, artifacts_root=self.runs_root)
        result = runner.run(on_tick=lambda live: sampler.sample(live.world))
        metrics = runner.metrics()
        store = runner.artifacts
        entrant = self.bundle(self.spec.entrant.bundle)
        coa_rows: dict[Side, Sequence[Mapping[str, Any]]] = {
            "BLUE": () if store is None else store.read_coa("BLUE"),
            "RED": () if store is None else store.read_coa("RED"),
        }
        routing_rows = () if store is None else store.read_routing()
        credit_text = "" if store is None else store.read_credit(entrant_side)
        anchor_credit_text = "" if store is None else store.read_credit(anchor_side)
        #: 폴백 명령은 runner가 `order_validity` 계상에서 뺐다(§4.11) — 진영별 값만 읽는다(#28).
        validity_by_side = metrics.get("order_validity_by_side", {})
        order_validity = float(
            validity_by_side.get(entrant_side, metrics.get("order_validity", 0.0))
        )
        anchor_order_validity = float(
            validity_by_side.get(anchor_side, metrics.get("order_validity", 0.0))
        )
        cost, over_cap, max_prompt = entrant_accounting(
            metrics=metrics,
            routing_rows=routing_rows,
            entrant_side=entrant_side,
            prompt_cap_tokens=self.spec.prompt_cap_tokens,
        )
        entrant_routing = tuple(row for row in routing_rows if row.get("side") == entrant_side)
        entrant_decisions, entrant_fallback = decision_counts(credit_text)
        model_calls = sum(1 for row in entrant_routing if row.get("chosen_tier") != "none")
        no_tier_fits = sum(1 for row in entrant_routing if row.get("reason") == "no_tier_fits")
        live = {
            side: sum(unit.strength for unit in runner.world.units if unit.side == side)
            for side in ("BLUE", "RED")
        }
        entrant_values = moe_for(
            self.moe,
            side=entrant_side,
            score=int(result.score.get(entrant_side, 0)),
            ticks=result.ticks,
            weight_sum=weight_sum,
            live_strength=live[entrant_side],
            initial_strength=initial[entrant_side],
            metrics=metrics,
            comms_uptime_milli=sampler.comms_uptime_milli(entrant_side),
            coa_rows=coa_rows[entrant_side],
        )
        anchor_values = moe_for(
            self.moe,
            side=anchor_side,
            score=int(result.score.get(anchor_side, 0)),
            ticks=result.ticks,
            weight_sum=weight_sum,
            live_strength=live[anchor_side],
            initial_strength=initial[anchor_side],
            metrics=metrics,
            comms_uptime_milli=sampler.comms_uptime_milli(anchor_side),
            coa_rows=coa_rows[anchor_side],
        )
        approval = metrics.get("approval", {})
        approval_block: Mapping[str, Any] = approval if isinstance(approval, Mapping) else {}
        operator_rows = () if store is None else store.read_operator()
        entrant_rates = approval_rates(operator_rows, entrant_side)
        anchor_rates = approval_rates(operator_rows, anchor_side)
        credit_entrant = credit_mean(credit_text)
        credit_anchor = credit_mean(anchor_credit_text)
        self._charge += cost
        return EngagementRow(
            match_id=match_id,
            season_id=self.spec.id,
            rung=rung,
            seed=seed,
            seed_set=seed_set,
            entrant=entrant.bundle_id,
            entrant_generation=entrant.generation,
            entrant_side=entrant_side,
            anchor=chosen.label,
            anchor_side=anchor_side,
            ticks=result.ticks,
            ended=result.end_reason,
            winner=result.winner,
            score={
                "BLUE": int(result.score.get("BLUE", 0)),
                "RED": int(result.score.get("RED", 0)),
            },
            entrant_moe=entrant_values,
            anchor_moe=anchor_values,
            order_validity=order_validity,
            anchor_order_validity=anchor_order_validity,
            cost_usd_micro=cost,
            over_cap_actual=over_cap,
            max_prompt_tokens=max_prompt,
            entrant_decisions=entrant_decisions,
            entrant_fallback_decisions=entrant_fallback,
            entrant_model_calls=model_calls,
            entrant_no_tier_fits=no_tier_fits,
            ontology_hash=str(_manifest_hash(runner)),
            approval_enabled=bool(approval_block.get("enabled", False)),
            entrant_reject_rate=entrant_rates[0],
            anchor_reject_rate=anchor_rates[0],
            entrant_modify_rate=entrant_rates[1],
            anchor_modify_rate=anchor_rates[1],
            entrant_credit_mean_milli=credit_entrant,
            anchor_credit_mean_milli=credit_anchor,
            anchor_bundle_hash=anchor_bundle.bundle_hash,
            entrant_bundle_hash=entrant.bundle_hash,
        )

    # ---------- 한 rung ----------

    def run_rung(self, rung: int, n: int, *, budget: SuiteBudget | None = None) -> RungResult:
        """rung 하나 — 진화 시드 n개 + held-out 시드 n개, 각각 짝(스왑 포함)."""
        tag = f"r{rung}"
        rows: list[EngagementRow] = []
        stopped = False
        for anchor in self.spec.anchors:
            for seed_set in ("evol", "holdout"):
                for seed in self.spec.seeds_for(seed_set, n):
                    if stopped:
                        break
                    try:
                        if budget is not None:
                            budget.assert_can_start(projected_micro=self._last_pair_cost)
                    except BudgetExhausted:
                        stopped = True
                        if budget is not None:
                            budget.mark_stopped()
                        break
                    pair = self.run_pair(
                        seed=seed, seed_set=seed_set, rung=rung, tag=tag, anchor=anchor
                    )
                    rows.extend(pair)
                    self._last_pair_cost = sum(row.cost_usd_micro for row in pair)
                    if budget is not None:
                        budget.charge(self._last_pair_cost)
        return RungResult(rung=rung, n=n, rows=tuple(rows), stopped_by_budget=stopped)

    # ---------- 사다리 ----------

    def run(
        self,
        *,
        candidate: str | None = None,
        early_stop: Callable[[RungResult], str | None] | None = None,
    ) -> SeasonResult:
        """사다리 전체. `early_stop`이 이유를 돌려주면 거기서 멈춘다(조기 탈락)."""
        self.load(candidate=candidate)
        pins = self.anchor_pins()
        if self.spec.provider_mode == "real":
            # 실측은 플래그와 상한이 둘 다 있어야 시작한다(AGENTS §6.5).
            decision = self.gate.evaluate(needs_real=True)
            limit_micro = decision.max_usd_micro
            if not self.spec.prices_configured:
                # 단가표가 없으면 토큰은 세지만 비용이 0으로 남아 상한을 강제할 수 없다.
                # 0원짜리 실측은 "비용"을 주장할 수 없으므로 시작 전에 멈춘다(§6.5, SD-7).
                raise SeasonError(
                    "real season needs a price card: add [budget] price_usd_micro_per_1k_in / "
                    "price_usd_micro_per_1k_out (and in_cached) to the season file — without it "
                    "every engagement records cost 0 and "
                    f"{ENV_MAX_USD} cannot be enforced"
                )
        else:
            decision = self.gate.evaluate(needs_real=False)
            limit_micro = None
        if self.spec.max_usd is not None:
            spec_micro = round(self.spec.max_usd * 1_000_000)
            limit_micro = spec_micro if limit_micro is None else min(limit_micro, spec_micro)
        budget = SuiteBudget(limit_micro)
        rungs: list[RungResult] = []
        stopped_reason: str | None = None
        truncated = False
        for index, n in enumerate(self.spec.rungs, start=1):
            result = self.run_rung(index, n, budget=budget)
            rungs.append(result)
            if result.stopped_by_budget:
                truncated = True
                stopped_reason = "budget"
                break
            if early_stop is not None:
                reason = early_stop(result)
                if reason is not None:
                    stopped_reason = reason
                    break
        summary = budget.summary()
        return SeasonResult(
            spec=self.spec,
            entrant=self.bundle(self.spec.entrant.bundle),
            rungs=tuple(rungs),
            truncated=truncated,
            stopped_reason=stopped_reason,
            budget={
                "limit_usd": summary.limit_usd,
                "spent_usd": summary.spent_usd,
                "stopped_early": summary.stopped_early,
            },
            anchor_pins=pins,
        )


def _other(side: Side) -> Side:
    return "RED" if side == "BLUE" else "BLUE"


def canonical_digest(payload: Any) -> str:
    """정규 JSON(`sort_keys`·공백 없음)의 sha256 — `gate.py`의 `digest`와 같은 정규화다."""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def result_payload(result: SeasonResult) -> dict[str, Any]:
    """`season.json` 본문 — 시즌 스펙·요약·교전 행 전부(벽시계 없음)."""
    payload = result.as_dict()
    payload["rows"] = [row.as_dict() for rung in result.rungs for row in rung.rows]
    return payload


def result_hashes(result: SeasonResult) -> tuple[str, str]:
    """`(season_spec_hash, season_result_hash)` — 스펙 해시와 결과 전체 해시(#38)."""
    return (
        canonical_digest(result.spec.as_dict()),
        canonical_digest(result_payload(result)),
    )


def stored_result_hashes(path: Path | str) -> tuple[str, str]:
    """저장된 `season.json`에서 `(season_spec_hash, season_result_hash)`를 다시 계산한다.

    파일이 없으면 `FileNotFoundError`, `season-v1` 스키마나 형태가 아니면 `SeasonError`를
    던진다. 내용이 조금이라도 바뀌면 해시가 달라지므로 승격 증거와의 대조에 쓸 수 있다.
    """
    file = Path(path)
    try:
        payload = json.loads(file.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SeasonError(f"season.json is not valid JSON: {file}") from exc
    if (
        not isinstance(payload, dict)
        or payload.get("schema") != SEASON_SCHEMA
        or not isinstance(payload.get("season"), dict)
        or not isinstance(payload.get("rows"), list)
    ):
        raise SeasonError(f"not a {SEASON_SCHEMA} season.json file: {file}")
    return canonical_digest(payload["season"]), canonical_digest(payload)


def write_result(out_dir: Path | str, result: SeasonResult) -> Path:
    """`season.json` — 시즌 정의·사다리 요약·교전 행·예산(벽시계 없음)."""
    root = Path(out_dir)
    root.mkdir(parents=True, exist_ok=True)
    payload = result_payload(result)
    path = root / "season.json"
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def _moe_values(data: Mapping[str, Any]) -> MoeValues:
    source = data.get("source")
    block: Mapping[str, Any] = source if isinstance(source, Mapping) else {}
    coverage = data.get("rationale_coverage_milli")
    return MoeValues(
        objective_attainment=int(data.get("objective_attainment", 0)),
        force_preservation=int(data.get("force_preservation", 0)),
        readiness=int(data.get("readiness", 0)),
        mission_success=bool(data.get("mission_success", False)),
        rationale_coverage_milli=None if coverage is None else int(coverage),
        rationale_dropped=int(data.get("rationale_dropped", 0)),
        score=int(block.get("score", 0)),
        ticks=int(block.get("ticks", 0)),
        msr_uptime_milli=int(block.get("msr_uptime_milli", 0)),
        comms_uptime_milli=int(block.get("comms_uptime_milli", 0)),
    )


def load_rows(path: Path | str) -> tuple[EngagementRow, ...]:
    """저장된 `season.json` → 교전 행. 진단·표 재생성이 시즌을 다시 돌리지 않게 한다."""
    payload: dict[str, Any] = json.loads(Path(path).read_text(encoding="utf-8"))
    rows: list[EngagementRow] = []
    for raw in payload.get("rows", []):
        if not isinstance(raw, Mapping):
            continue
        seed_set = str(raw.get("seed_set", "evol"))
        rows.append(
            EngagementRow(
                match_id=str(raw["match_id"]),
                season_id=str(raw["season_id"]),
                rung=int(raw.get("rung", 1)),
                seed=int(raw["seed"]),
                seed_set="holdout" if seed_set == "holdout" else "evol",
                entrant=str(raw["entrant"]),
                entrant_generation=int(raw.get("entrant_generation", 0)),
                entrant_side="BLUE" if raw.get("entrant_side") == "BLUE" else "RED",
                anchor=str(raw["anchor"]),
                anchor_side="BLUE" if raw.get("anchor_side") == "BLUE" else "RED",
                ticks=int(raw.get("ticks", 0)),
                ended=str(raw.get("ended", "")),
                winner=_side_or_none(raw.get("winner")),
                score={
                    "BLUE": int(raw.get("score", {}).get("BLUE", 0)),
                    "RED": int(raw.get("score", {}).get("RED", 0)),
                },
                entrant_moe=_moe_values(raw.get("entrant_moe", {})),
                anchor_moe=_moe_values(raw.get("anchor_moe", {})),
                order_validity=float(raw.get("order_validity", 0.0)),
                anchor_order_validity=float(
                    raw.get("anchor_order_validity", raw.get("order_validity", 0.0))
                ),
                cost_usd_micro=int(raw.get("cost_usd_micro", 0)),
                over_cap_actual=int(raw.get("over_cap_actual", 0)),
                max_prompt_tokens=int(raw.get("max_prompt_tokens", 0)),
                entrant_decisions=int(raw.get("entrant_decisions", 0)),
                entrant_fallback_decisions=int(raw.get("entrant_fallback_decisions", 0)),
                entrant_model_calls=int(raw.get("entrant_model_calls", 0)),
                entrant_no_tier_fits=int(raw.get("entrant_no_tier_fits", 0)),
                ontology_hash=str(raw.get("ontology_hash", "")),
                approval_enabled=bool(raw.get("approval_enabled", False)),
                entrant_reject_rate=_float_or_none(raw.get("entrant_reject_rate")),
                anchor_reject_rate=_float_or_none(raw.get("anchor_reject_rate")),
                entrant_modify_rate=_float_or_none(raw.get("entrant_modify_rate")),
                anchor_modify_rate=_float_or_none(raw.get("anchor_modify_rate")),
                entrant_credit_mean_milli=(
                    int(raw["entrant_credit_mean_milli"])
                    if isinstance(raw.get("entrant_credit_mean_milli"), int)
                    else None
                ),
                anchor_credit_mean_milli=(
                    int(raw["anchor_credit_mean_milli"])
                    if isinstance(raw.get("anchor_credit_mean_milli"), int)
                    else None
                ),
                anchor_bundle_hash=str(raw.get("anchor_bundle_hash", "")),
                entrant_bundle_hash=str(raw.get("entrant_bundle_hash", "")),
            )
        )
    return tuple(rows)


def _side_or_none(value: object) -> Side | None:
    if value == "BLUE":
        return "BLUE"
    if value == "RED":
        return "RED"
    return None


def _float_or_none(value: object) -> float | None:
    if isinstance(value, int | float):
        return round(float(value), 4)
    return None


def _participant(row: Mapping[str, Any], *, fallback_id: bool = False) -> Participant:
    side = str(row.get("side", "RED"))
    if side not in {"BLUE", "RED"}:
        raise SeasonError(f"participant side must be BLUE or RED (got {side!r})")
    bundle_id = str(row.get("bundle", ""))
    if not bundle_id:
        raise SeasonError("participant needs a bundle id")
    label = row.get("id")
    return Participant(
        bundle=bundle_id,
        side="BLUE" if side == "BLUE" else "RED",
        anchor_id=str(label) if label else (bundle_id if fallback_id else None),
    )


def _provider_mode(value: object) -> ProviderMode:
    text = str(value)
    if text not in {"fixture", "real"}:
        raise SeasonError(f"provider_mode must be fixture or real (got {text!r})")
    return "fixture" if text == "fixture" else "real"


#: 승인 큐가 종결로 세는 감사 이벤트 — `held`·`notice`는 대기·통보라 분모가 아니다.
RESOLVED_EVENTS: Final[frozenset[str]] = frozenset(
    {"approved", "modified", "rejected", "expired", "auto_approved"}
)


def _estimated_tokens(row: Mapping[str, Any]) -> int:
    budget = row.get("prompt_budget")
    if not isinstance(budget, Mapping):
        return 0
    return int(budget.get("estimated_tokens", 0) or 0)


def entrant_accounting(
    *,
    metrics: Mapping[str, Any],
    routing_rows: Sequence[Mapping[str, Any]],
    entrant_side: Side,
    prompt_cap_tokens: int,
) -> tuple[int, int, int]:
    """게이트 계상 중 비용·프롬프트 초과를 후보 진영 값으로만 계산한다(#28).

    반환은 `(cost_usd_micro, over_cap_actual, max_prompt_tokens)`다. 유효율은 runner가
    진영별로 이미 계상한다(`metrics.order_validity_by_side`). 비용은 `metrics.llm[side]`,
    초과·최대 토큰은 라우팅 로그의 `side`로 후보만 고른다.
    """
    llm = metrics.get("llm")
    side_llm = llm.get(entrant_side) if isinstance(llm, Mapping) else None
    block: Mapping[str, Any] = side_llm if isinstance(side_llm, Mapping) else {}
    cost = int(block.get("cost_usd_micro", 0) or 0)
    own_routing = [row for row in routing_rows if row.get("side") == entrant_side]
    over_cap = sum(
        1
        for row in own_routing
        if row.get("chosen_tier") != "none" and _estimated_tokens(row) > prompt_cap_tokens
    )
    max_prompt = max(
        (_estimated_tokens(row) for row in own_routing),
        default=0,
    )
    return cost, over_cap, max_prompt


def _credit_rows(text: str) -> list[Mapping[str, Any]]:
    rows: list[Mapping[str, Any]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        row = json.loads(stripped)
        if isinstance(row, Mapping):
            rows.append(row)
    return rows


def _counted(row: Mapping[str, Any]) -> bool:
    """집계 대상 행인가 — 워밍업·절단 행은 뺀다(`harness/credit.py`의 `eval_eligible` 기준, #28)."""
    tick = row.get("tick")
    return (
        isinstance(tick, int)
        and tick >= WARMUP_TICKS
        and not bool(row.get("truncated_short"))
        and not bool(row.get("truncated_long"))
    )


def decision_counts(text: str) -> tuple[int, int]:
    """`credit.{SIDE}.jsonl` 본문 → (집계 대상 결정 수, 그중 폴백 결정 수). G-12의 입력(#19).

    분모는 `credit_mean`과 같은 기준이다 — 워밍업·절단 행은 뺀다. 폴백 행은 **분자에 들어가므로**
    뺄 수 없다(그것이 G-12가 재는 값이다).
    """
    rows = [row for row in _credit_rows(text) if _counted(row)]
    return len(rows), sum(1 for row in rows if bool(row.get("fallback")))


def credit_mean(text: str) -> int | None:
    """`credit.{SIDE}.jsonl` 본문 → `eval_eligible` 행만의 평균(‰). 빈 표본은 `None`이다.

    `harness/credit.py`의 `DecisionRecord.eval_eligible`와 같은 기준이다 — 워밍업
    (`tick < WARMUP_TICKS`)과 절단(`truncated_short`/`truncated_long`) 행은 뺀다(#28).
    폴백 결정도 뺀다 — 하네스 안전망이 낸 결정은 후보의 것이 아니다(§4.11, #19).
    """
    values: list[int] = []
    for row in _credit_rows(text):
        value = row.get("credit_milli")
        if not isinstance(value, int) or not _counted(row) or bool(row.get("fallback")):
            continue
        values.append(value)
    if not values:
        return None
    return sum(values) // len(values)


def approval_rates(
    rows: Sequence[Mapping[str, Any]], side: Side
) -> tuple[float | None, float | None]:
    """진영 하나의 (`reject_rate`, `modify_rate`) — `operator.jsonl` 행에서 센다(G-10).

    `metrics.approval`은 두 진영이 섞인 집계라 앵커 대비 비교에 쓸 수 없다. 감사 행에는 진영이
    있으므로 여기서 나눈다(자동 승인은 "오퍼레이터가 뒤집지 않았다"로 분모에 넣는다).
    """
    own = [row for row in rows if row.get("side") == side and row.get("event") in RESOLVED_EVENTS]
    if not own:
        return None, None
    rejected = sum(1 for row in own if row.get("event") == "rejected")
    modified = sum(1 for row in own if row.get("event") == "modified")
    return round(rejected / len(own), 4), round(modified / len(own), 4)


def _manifest_hash(runner: MatchRunner) -> str:
    """교전이 쓴 온톨로지 지문(manifest·해시 계약 v2와 같은 값)."""
    return str(runner.world.ontology_hash)
