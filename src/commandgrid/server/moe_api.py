"""작전 효과(MOE) 블록 — 오퍼레이터 콘솔 ⑥의 시계열 (설계 §4.8 ⑥, §11.3, P4-9).

점수가 아니라 **벡터**다. 콘솔은 목표 달성률 하나로 "이겼다"고 말하지 않고, 같은 순간의 다섯
값(목표 달성·전력 보존·가동률·근거 충실도·비용/결정)을 시간축 위에 나란히 놓는다.

세 가지를 지킨다.

- **계산은 이미 있는 산식이다.** `evals/opeval/moe.py`의 순수 함수(`objective_attainment`·
  `force_preservation`·`readiness`·`rationale_stats`·`msr_uptime_milli`)를 그대로 부른다.
  서버가 자기 산식을 만들면 콘솔이 말하는 MOE와 시즌 평가표의 MOE가 갈라진다.
- **미측정은 `None`이지 0이 아니다.** 통신 가동률은 틱 표본(`MoeSampler`)이 있어야만 말할 수
  있다. 표본이 없으면 `comms_uptime_milli`·`readiness`·`mission_success`가 `None`이다 — 0으로
  적으면 "통신이 죽은 판"과 "아직 안 잰 판"이 같아진다.
- **세계를 바꾸지 않는다.** 표본은 틱 훅에서 세기만 하고(I-5), 시계열은 서버 메모리에만 있다
  (해시·리플레이 계약과 무관).

심판(`moe.toml`)은 **시나리오별 데이터**다. 있으면 `mission_success`를 판정하고, 없으면
판정하지 않는다(`judge: null`) — 심판 없는 "성공"을 만들지 않는다(§10.8).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any, Final

from ..core.ids import Side
from ..core.world import WorldState
from ..evals.opeval.moe import (
    MOE_SCHEMA,
    MoeConfig,
    force_preservation,
    load_moe_config,
    msr_uptime_milli,
    objective_attainment,
    objective_weight_sum,
    rationale_stats,
    readiness,
)
from ..harness.runner import MatchRunner

SIDES: Final[tuple[Side, ...]] = ("BLUE", "RED")
#: 시계열 표본 간격(틱). 100틱 = 1초 — 화면의 나머지 상태 주기와 같다.
SAMPLE_EVERY_TICKS: Final[int] = 100
#: 시계열 최대 점 수. 120점 = 2분(1배속).
MAX_SERIES_POINTS: Final[int] = 120
#: 비용/결정을 재는 창(최근 결정 수). 판정이 아니라 **표시용 최근값**이다.
COST_WINDOW_DECISIONS: Final[int] = 200


def _candidate_judge_paths(scenario_id: str) -> tuple[Path, ...]:
    """`moe.toml` 후보 경로 — 현재 작업 디렉터리와 저장소 뿌리(패키지 기준) 둘 다 본다."""
    relative = Path("opeval") / "scenarios" / scenario_id / "moe.toml"
    #: `src/commandgrid/server/moe_api.py` → parents[3] = 저장소 뿌리.
    repo_root = Path(__file__).resolve().parents[3]
    return (Path.cwd() / relative, repo_root / relative)


@lru_cache(maxsize=8)
def judge_for(scenario_id: str) -> MoeConfig | None:
    """시나리오의 심판(`moe.toml`). 없으면 `None` — 판정하지 않는다."""
    for path in _candidate_judge_paths(scenario_id):
        if path.is_file():
            try:
                return load_moe_config(path)
            except ValueError:
                # 깨진 심판으로 "성공"을 만들지 않는다. 콘솔은 `judge: null`로 보여 준다.
                return None
    return None


def initial_strength(world: WorldState, side: Side) -> int:
    """교전 시작 편성 — 첫 틱의 살아 있는 부대 편성 합(불변이므로 한 번 세면 된다)."""
    return sum(unit.strength for unit in world.units if unit.side == side)


class MoeTracker:
    """한 매치의 MOE 표본 — 통신 가동률(틱마다)과 벡터 시계열(1초마다).

    `MatchRuntime`이 러너의 틱 훅으로 부른다. 표본은 서버 메모리에만 있고 세계·해시에 닿지
    않는다(I-5). 같은 시드의 두 판은 같은 틱에서 같은 표본을 내므로 화면도 같다.
    """

    def __init__(
        self,
        *,
        sample_every_ticks: int = SAMPLE_EVERY_TICKS,
        max_points: int = MAX_SERIES_POINTS,
    ) -> None:
        self._comms_ticks: dict[Side, int] = {side: 0 for side in SIDES}
        self._comms_linked: dict[Side, int] = {side: 0 for side in SIDES}
        self._initial: dict[Side, int] = {side: 0 for side in SIDES}
        self._initialized = False
        self._series: list[dict[str, Any]] = []
        self._last_sample_tick = -1
        self._every = max(1, sample_every_ticks)
        self._max_points = max(1, max_points)

    # ---------- 표본 ----------

    def prime(self, world: WorldState) -> None:
        """교전 시작 세계로 기준값만 세운다 — 리플레이가 보존율을 잴 수 있게(표본은 없다)."""
        self._initial = {side: initial_strength(world, side) for side in SIDES}
        self._initialized = True

    def sample(self, runner: MatchRunner) -> None:
        """틱 하나. 세계를 바꾸지 않고 세기만 한다."""
        world = runner.world
        if not self._initialized:
            self._initial = {side: initial_strength(world, side) for side in SIDES}
            self._initialized = True
        formations = tuple(world.formations)
        for side in SIDES:
            own = [formation for formation in formations if formation.side == side]
            if not own:
                continue
            self._comms_ticks[side] += 1
            self._comms_linked[side] += sum(1 for item in own if item.comms != "SEVERED")
        if world.tick - self._last_sample_tick >= self._every:
            self._last_sample_tick = world.tick
            self._record(runner)

    def _record(self, runner: MatchRunner) -> None:
        world = runner.world
        rows = {side: runner.coa_rows(side) for side in SIDES}
        sides = {
            side: side_values(
                world,
                side=side,
                coa_rows=rows[side],
                comms_uptime_milli=self.comms_uptime_milli(side),
                initial_strength=self._initial.get(side, 0),
                judge=None,
            )
            for side in SIDES
        }
        point: dict[str, Any] = {"tick": world.tick}
        for side in SIDES:
            values = sides[side]
            point[side] = {
                key: values[key]
                for key in (
                    "objective_attainment",
                    "force_preservation",
                    "readiness",
                    "rationale_coverage_milli",
                )
            }
        self._series.append(point)
        if len(self._series) > self._max_points:
            del self._series[: len(self._series) - self._max_points]

    # ---------- 조회 ----------

    def comms_uptime_milli(self, side: Side) -> int | None:
        """`SEVERED`가 아닌 편성-틱의 비율. 표본이 없으면 `None`(아직 안 쟀다)."""
        ticks = self._comms_ticks[side]
        if ticks <= 0:
            return None
        return min(1000, 1000 * self._comms_linked[side] // ticks)

    def initial(self, side: Side) -> int:
        return self._initial.get(side, 0)

    @property
    def initialized(self) -> bool:
        return self._initialized

    def series(self) -> list[dict[str, Any]]:
        return [dict(point) for point in self._series]

    def samples(self, side: Side) -> int:
        return self._comms_ticks[side]


def msr_uptime(world: WorldState, side: Side) -> float:
    """MSR 가동률(0..1) — `metrics.msr_uptime`와 같은 값이되 세계에서 바로 센다."""
    route = world.route_of(side)
    if route is None:
        return 0.0
    elapsed = max(1, world.tick)
    return round(min(1.0, route.uptime_ticks / elapsed), 4)


def side_values(
    world: WorldState,
    *,
    side: Side,
    coa_rows: Sequence[Mapping[str, Any]],
    comms_uptime_milli: int | None,
    initial_strength: int,
    judge: MoeConfig | None,
) -> dict[str, Any]:
    """한 진영의 MOE 벡터 — 값·재료·판정을 함께 돌려준다(콘솔 ⑥이 그대로 그린다)."""
    weights = {str(item.objective_id): int(item.weight) for item in world.objectives}
    weight_sum = objective_weight_sum(weights.values())
    live = sum(unit.strength for unit in world.units if unit.side == side)
    score = world.score(side)
    attainment = objective_attainment(score, weight_sum, world.tick)
    preservation = None if initial_strength <= 0 else force_preservation(live, initial_strength)
    msr_milli = msr_uptime_milli({"msr_uptime": {side: msr_uptime(world, side)}}, side)
    ready = None if comms_uptime_milli is None else readiness(msr_milli, comms_uptime_milli)
    coverage, dropped = rationale_stats(coa_rows)
    mission_success = (
        None
        if judge is None or ready is None or preservation is None
        else judge.success(attainment, preservation, ready)
    )
    return {
        "objective_attainment": attainment,
        "force_preservation": preservation,
        "readiness": ready,
        "rationale_coverage_milli": coverage,
        "rationale_dropped": dropped,
        "mission_success": mission_success,
        "source": {
            "score": score,
            "ticks": world.tick,
            "weight_sum": weight_sum,
            "live_strength": live,
            "initial_strength": initial_strength,
            "msr_uptime_milli": msr_milli,
            "comms_uptime_milli": comms_uptime_milli,
        },
    }


def cost_per_decision(routing_rows: Sequence[Any]) -> tuple[int | None, int]:
    """최근 결정 창의 호출 비용/결정(µUSD). 결정이 없으면 `None`(0이 아니다)."""
    window = list(routing_rows)[-COST_WINDOW_DECISIONS:]
    spent = sum(int(getattr(row, "cost_usd_micro", 0) or 0) for row in window)
    calls = sum(1 for row in window if getattr(row, "chosen_tier", "none") != "none")
    if calls <= 0:
        return None, len(window)
    return spent // calls, len(window)


def moe_block(
    world: WorldState,
    *,
    tracker: MoeTracker,
    coa_rows: Mapping[Side, Sequence[Mapping[str, Any]]],
    routing_rows: Sequence[Any] = (),
    sides: Sequence[Side] = SIDES,
) -> dict[str, Any]:
    """`state` 메시지의 `moe` 블록(설계 §4.8 ⑥).

    `sides`는 `fog` 뷰 격리를 위해 좁힐 수 있다 — 좁힌 진영 외의 값은 **아예 만들지 않는다**.
    """
    scenario_id = world.scenario_id
    judge = judge_for(scenario_id)
    values: dict[str, Any] = {}
    for side in sides:
        block = side_values(
            world,
            side=side,
            coa_rows=coa_rows.get(side, ()),
            comms_uptime_milli=tracker.comms_uptime_milli(side),
            initial_strength=tracker.initial(side),
            judge=judge,
        )
        cost, window = cost_per_decision(routing_rows)
        block["cost_per_decision_usd_micro"] = cost
        block["cost_window_decisions"] = window
        values[side] = block
    series = [
        {"tick": point["tick"], **{side: point[side] for side in sides if side in point}}
        for point in tracker.series()
    ]
    return {
        "schema": MOE_SCHEMA,
        "tick": world.tick,
        "judge": None
        if judge is None
        else {
            "scenario_id": scenario_id,
            "success": {
                "objective_attainment_min": judge.objective_attainment_min,
                "force_preservation_min": judge.force_preservation_min,
                "readiness_min": judge.readiness_min,
            },
        },
        "sides": values,
        "sample_every_ticks": SAMPLE_EVERY_TICKS,
        "series": series,
    }
