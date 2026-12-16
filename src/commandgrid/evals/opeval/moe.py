"""작전 효과(MOE) — 점수가 아니라 벡터 (설계 §11.3, P4-8).

`mission_success_rate`가 `win_rate`의 자리를 대신한다(§2.3). 그 비율 하나로는 "이겼지만 전력을 다
태운" 판과 "졌지만 보존한" 판을 구분할 수 없으므로, 임무 성공 옆에 **MOE 벡터**를 항상 같이 쓴다.

| 값 | 정의(§11.3) | 재료 |
|---|---|---|
| `objective_attainment` | `1000 x Σ w held / Σ w elapsed` | `world.score(side)` + 목표 가중치 |
| `force_preservation` | `1000 x Σ live / Σ initial` | 교전 시작·종료의 부대 전력 |
| `readiness` | `(msr + comms uptime) / 2` | 보급 가동률(`metrics.msr_uptime`) + 통신 표본 |
| `rationale_coverage` | 유효 근거 있는 COA / COA | `coa.{SIDE}.jsonl` `verdict.coverage_milli` |
| `mission_success` | `moe.toml`의 세 문턱을 **모두** 넘음 | 위 값 + 시나리오 심판 |

세 가지를 지킨다.

- **새 시뮬레이션이 없다**(§1.7). 모든 값은 이미 있는 세계·아티팩트에서 파생한다. 유일한 계측은
  통신 가동률인데, 코어에 누적기가 없으므로(코어 변경 금지, SD-1) 하네스의 틱 훅에서 **표본만**
  센다 — 세계를 바꾸지 않는다(I-5).
- **미측정은 `None`이지 0이 아니다.** COA가 한 건도 없는 판(룰봇·승인 꺼짐)의 `rationale_coverage`는
  0이 아니라 `None`이다. 0으로 적으면 "근거가 없는 판단"과 "판단이 없는 판"이 같아진다.
- **심판은 데이터다.** 성공 문턱·목표 가중치는 `moe.toml`(시나리오별)에 있고 학습 대상이 아니다
  (§10.8). 이 모듈은 그 값을 읽어 판정만 한다 — 문턱을 계산해서 만들지 않는다.
"""

from __future__ import annotations

import tomllib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from ...core.ids import Side

#: 파일·게이트가 함께 쓰는 스키마 이름.
MOE_SCHEMA: Final[str] = "moe-v1"

SIDES: Final[tuple[Side, ...]] = ("BLUE", "RED")

#: `moe.toml`의 기본 문턱(DQ-11). 파일이 없으면 이 값으로 판정하지 않고 **거부**한다 —
#: 심판이 없는 채로 "성공"을 만들지 않는다.
DEFAULT_SUCCESS: Final[Mapping[str, int]] = {
    "objective_attainment_min": 600,
    "force_preservation_min": 600,
    "readiness_min": 700,
}


class MoeError(ValueError):
    """MOE 설정·입력이 계약을 어겼다. 조용히 기본값으로 대체하지 않는다."""


@dataclass(frozen=True)
class MoeConfig:
    """시나리오 하나의 심판(`opeval/scenarios/{scenario}/moe.toml`).

    `objective_weight`는 **선언**이다. 실제 달성률 계산은 세계의 목표 가중치를 쓰고, 선언과
    세계가 어긋나면 `validate_against`가 잡는다 — 심판이 시나리오와 다른 것을 재지 않게.
    """

    objective_attainment_min: int = DEFAULT_SUCCESS["objective_attainment_min"]
    force_preservation_min: int = DEFAULT_SUCCESS["force_preservation_min"]
    readiness_min: int = DEFAULT_SUCCESS["readiness_min"]
    objective_weight: Mapping[str, int] | None = None

    def success(self, attainment: int, preservation: int, readiness_milli: int) -> bool:
        """세 문턱을 **모두** 넘어야 임무 성공이다(§11.3)."""
        return (
            attainment >= self.objective_attainment_min
            and preservation >= self.force_preservation_min
            and readiness_milli >= self.readiness_min
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": MOE_SCHEMA,
            "success": {
                "objective_attainment_min": self.objective_attainment_min,
                "force_preservation_min": self.force_preservation_min,
                "readiness_min": self.readiness_min,
            },
            "objective_weight": (
                None if self.objective_weight is None else dict(self.objective_weight)
            ),
        }

    def validate_against(self, weights: Mapping[str, int]) -> None:
        """선언한 목표 가중치가 시나리오의 것과 같은가(다르면 심판이 다른 판을 잰다)."""
        if self.objective_weight is None:
            return
        if dict(self.objective_weight) != dict(weights):
            raise MoeError(
                f"moe.toml objective_weight {dict(self.objective_weight)} does not match the "
                f"scenario objectives {dict(weights)}"
            )


def parse_moe_config(data: Mapping[str, Any]) -> MoeConfig:
    """TOML 매핑 → `MoeConfig`. 모르는 키는 거부한다(오타가 문턱을 조용히 지나가지 않게)."""
    if not data:
        raise MoeError("moe config is empty: a season needs a judge (moe.toml)")
    success: Mapping[str, Any] = data.get("success", {})
    unknown = set(success) - set(DEFAULT_SUCCESS)
    if unknown:
        raise MoeError(f"unknown [success] keys: {sorted(unknown)}")
    values = {key: int(success.get(key, default)) for key, default in DEFAULT_SUCCESS.items()}
    weights_raw: Mapping[str, Any] = data.get("objective_weight", {})
    weights = {str(key): int(value) for key, value in weights_raw.items()} if weights_raw else None
    for name, value in values.items():
        if value < 0 or value > 1000:
            raise MoeError(f"[success] {name} must be within 0..1000 (got {value})")
    return MoeConfig(
        objective_attainment_min=values["objective_attainment_min"],
        force_preservation_min=values["force_preservation_min"],
        readiness_min=values["readiness_min"],
        objective_weight=weights,
    )


def load_moe_config(path: Path | str) -> MoeConfig:
    """`moe.toml` 읽기. 파일이 없으면 `MoeError` — 심판 없이 시즌을 돌리지 않는다."""
    file = Path(path)
    if not file.is_file():
        raise MoeError(f"moe config not found: {file}")
    return parse_moe_config(tomllib.loads(file.read_text(encoding="utf-8")))


# ---------------------------------------------------------------------------
# 값 — 순수 산식
# ---------------------------------------------------------------------------


def objective_attainment(score: int, weight_sum: int, elapsed_ticks: int) -> int:
    """`1000 · score / (Σ w_i · elapsed)` — 0..1000 정수(§11.3)."""
    denominator = max(1, weight_sum) * max(1, elapsed_ticks)
    return min(1000, 1000 * max(0, score) // denominator)


def force_preservation(live_strength: int, initial_strength: int) -> int:
    """`1000 · Σ strength_live / Σ strength_initial` — 0..1000 정수(§11.3)."""
    if initial_strength <= 0:
        return 0
    return min(1000, max(0, 1000 * live_strength // initial_strength))


def readiness(msr_uptime_milli: int, comms_uptime_milli: int) -> int:
    """`(msr_uptime_milli + comms_uptime_milli) / 2` — 보급·통신 가동률의 평균(§11.3)."""
    return (max(0, msr_uptime_milli) + max(0, comms_uptime_milli)) // 2


def objective_weight_sum(weights: Iterable[int]) -> int:
    return sum(max(0, weight) for weight in weights)


def rationale_stats(rows: Sequence[Mapping[str, Any]]) -> tuple[int | None, int]:
    """`coa.{SIDE}.jsonl` 행 → (`coverage_milli`, `dropped`).

    행이 없으면 커버리지는 `None`이다 — 판단이 없는 판에 "근거 충분"도 "근거 없음"도 붙이지
    않는다. `dropped`는 실제로 버려진 근거 참조 수의 합이다(I-14).
    """
    if not rows:
        return None, 0
    total_milli = 0
    dropped = 0
    for row in rows:
        verdict = row.get("verdict")
        block: Mapping[str, Any] = verdict if isinstance(verdict, Mapping) else {}
        total_milli += int(block.get("coverage_milli", 0) or 0)
        dropped_rows = block.get("dropped_rationale")
        if isinstance(dropped_rows, Sequence) and not isinstance(dropped_rows, str | bytes):
            dropped += len(dropped_rows)
    return total_milli // len(rows), dropped


def msr_uptime_milli(metrics: Mapping[str, Any], side: Side) -> int:
    """`metrics.msr_uptime.<SIDE>`(0..1 비율) → ‰ 정수. 없으면 0이 아니라 0이다 — 측정된 값이다."""
    value = metrics.get("msr_uptime")
    block: Mapping[str, Any] = value if isinstance(value, Mapping) else {}
    ratio = block.get(side)
    if not isinstance(ratio, int | float):
        return 0
    return max(0, min(1000, round(float(ratio) * 1000)))


# ---------------------------------------------------------------------------
# 통신 가동률 표본 — 코어에 누적기가 없으므로 틱 훅에서 센다
# ---------------------------------------------------------------------------


class MoeSampler:
    """틱마다 진영별 편성 통신 상태를 세는 **관측자**.

    세계를 바꾸지 않고(I-5) 난수·시계를 쓰지 않는다. `comms_uptime_milli`는
    **`SEVERED`가 아닌 편성-틱의 비율**이다 — `DEGRADED`도 지휘가 이어지는 상태라 가동으로 센다
    (두절은 명령이 끊긴 상태다, §4.11).
    """

    def __init__(self) -> None:
        self._ticks: dict[Side, int] = {side: 0 for side in SIDES}
        self._linked: dict[Side, int] = {side: 0 for side in SIDES}

    def sample(self, world: Any) -> None:
        """한 틱 표본. `world`는 `WorldState`(순환 import를 피해 `Any`로 받는다)."""
        formations = tuple(getattr(world, "formations", ()))
        for side in SIDES:
            own = [formation for formation in formations if formation.side == side]
            if not own:
                continue
            self._ticks[side] += 1
            self._linked[side] += sum(1 for formation in own if formation.comms != "SEVERED")

    def comms_uptime_milli(self, side: Side) -> int:
        ticks = self._ticks[side]
        if ticks <= 0:
            return 0
        return min(1000, 1000 * self._linked[side] // ticks)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ticks": dict(sorted(self._ticks.items())),
            "comms_uptime_milli": {side: self.comms_uptime_milli(side) for side in SIDES},
        }


# ---------------------------------------------------------------------------
# 한 진영의 MOE
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MoeValues:
    """한 진영·한 교전의 MOE 벡터. 단일 점수로 접지 않는다(§11.3)."""

    objective_attainment: int
    force_preservation: int
    readiness: int
    mission_success: bool
    rationale_coverage_milli: int | None = None
    rationale_dropped: int = 0
    #: 재료 — 같은 이름의 값이 어디서 나왔는지 표에 남긴다.
    score: int = 0
    ticks: int = 0
    msr_uptime_milli: int = 0
    comms_uptime_milli: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "objective_attainment": self.objective_attainment,
            "force_preservation": self.force_preservation,
            "readiness": self.readiness,
            "rationale_coverage_milli": self.rationale_coverage_milli,
            "rationale_dropped": self.rationale_dropped,
            "mission_success": self.mission_success,
            "source": {
                "score": self.score,
                "ticks": self.ticks,
                "msr_uptime_milli": self.msr_uptime_milli,
                "comms_uptime_milli": self.comms_uptime_milli,
            },
        }


def moe_for(
    config: MoeConfig,
    *,
    side: Side,
    score: int,
    ticks: int,
    weight_sum: int,
    live_strength: int,
    initial_strength: int,
    metrics: Mapping[str, Any],
    comms_uptime_milli: int,
    coa_rows: Sequence[Mapping[str, Any]] = (),
) -> MoeValues:
    """한 진영의 MOE 벡터를 만든다. 모든 입력은 이미 측정된 값이다."""
    attainment = objective_attainment(score, weight_sum, ticks)
    preservation = force_preservation(live_strength, initial_strength)
    msr = msr_uptime_milli(metrics, side)
    ready = readiness(msr, comms_uptime_milli)
    coverage, dropped = rationale_stats(coa_rows)
    return MoeValues(
        objective_attainment=attainment,
        force_preservation=preservation,
        readiness=ready,
        mission_success=config.success(attainment, preservation, ready),
        rationale_coverage_milli=coverage,
        rationale_dropped=dropped,
        score=score,
        ticks=ticks,
        msr_uptime_milli=msr,
        comms_uptime_milli=comms_uptime_milli,
    )


def aggregate(values: Sequence[MoeValues]) -> dict[str, Any]:
    """여러 교전의 MOE 벡터 → 평균(정수). 표본 수를 항상 함께 쓴다(AGENTS §6.1)."""
    if not values:
        return {
            "objective_attainment": None,
            "force_preservation": None,
            "readiness": None,
            "mission_success_rate": None,
            "rationale_coverage_milli": None,
            "rationale_dropped": None,
            "n": 0,
        }
    count = len(values)
    coverages = [
        value.rationale_coverage_milli
        for value in values
        if value.rationale_coverage_milli is not None
    ]
    return {
        "objective_attainment": sum(v.objective_attainment for v in values) // count,
        "force_preservation": sum(v.force_preservation for v in values) // count,
        "readiness": sum(v.readiness for v in values) // count,
        "mission_success_rate": round(sum(1 for v in values if v.mission_success) / count, 4),
        "rationale_coverage_milli": (sum(coverages) // len(coverages) if coverages else None),
        "rationale_dropped": sum(v.rationale_dropped for v in values),
        "n": count,
    }


def scenario_objective_weights(world: Any) -> dict[str, int]:
    """시나리오 목표 가중치(선언 대조용). `world.objectives`의 `objective_id` → `weight`."""
    return {
        str(objective.objective_id): int(objective.weight)
        for objective in getattr(world, "objectives", ())
    }
