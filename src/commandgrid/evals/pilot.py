"""스크립트 인간 파일럿 — 인간 개입 트랙의 **결정론적 대역** (SPEC §6.4, §8.3).

실사람은 리플레이가 안 되고, 스위트는 같은 시드에서 같은 결과가 나와야 비교가 된다. 그래서
인간 A/B는 스크립트된 파일럿으로 돌린다. 파일럿은 서버 API가 쓰는 것과 **같은 경로**
(`MatchRunner.submit_human_order`)로 명령을 내므로 H-1(통신 우회 없음)·H-2(잠금)·H-6(만료)이
그대로 적용된다. 대역이라는 사실은 리포트의 `human` 열과 한계 절에 적힌다.

스크립트가 하는 일은 하나다: 지정한 틱에 자기 진영의 첫 번째 보병을 잡아 `hold`/`defend`를
내고, 그 부대는 잠금이 풀릴 때까지 AI가 건드리지 못한다(H-2). 그래서 "인간 개입 유무"의 차이는
승률이 아니라 **잠금으로 AI 명령이 거부된 수**(`by_reason.HUMAN_LOCK`)와 지표로 드러난다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ..core.ids import Side
from ..harness.runner import MatchRunner, MatchStateError

PilotKind = Literal["hold", "defend"]


class PilotAttempt(BaseModel):
    """파일럿이 낸(또는 못 낸) 개입 한 건. 리포트에 그대로 남는다."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    tick: int
    unit_id: str | None = None
    status: str
    reason: str | None = None


@dataclass
class ScriptedPilot:
    """지정한 틱에 인간 명령을 내는 결정론적 대역. `MatchRunner.run(on_tick=...)`에 그대로 준다."""

    side: Side = "BLUE"
    at_ticks: tuple[int, ...] = (60,)
    kind: PilotKind = "hold"
    attempts: list[PilotAttempt] = field(default_factory=list)

    def __call__(self, runner: MatchRunner) -> None:
        tick = runner.world.tick
        if tick not in self.at_ticks:
            return
        unit = self._pick_unit(runner)
        if unit is None:
            self.attempts.append(
                PilotAttempt(tick=tick, status="SKIPPED", reason="no alive infantry unit")
            )
            return
        payload = self._payload(unit, runner)
        try:
            verdict = runner.submit_human_order(side=self.side, payload=payload)
        except (MatchStateError, ValueError, KeyError) as exc:  # 인간 입력 오류는 데이터로
            self.attempts.append(
                PilotAttempt(
                    tick=tick, unit_id=str(unit["unit_id"]), status="ERROR", reason=str(exc)[:200]
                )
            )
            return
        self.attempts.append(
            PilotAttempt(
                tick=tick,
                unit_id=str(unit["unit_id"]),
                status=str(verdict.get("status", "?")),
                reason=(
                    None if verdict.get("reason") in (None, "ACCEPT") else str(verdict["reason"])
                ),
            )
        )

    def _pick_unit(self, runner: MatchRunner) -> dict[str, Any] | None:
        candidates = sorted(
            (
                {"unit_id": unit.unit_id, "kind": unit.kind, "sector": unit.sector}
                for unit in runner.world.units
                if unit.side == self.side and unit.alive
            ),
            key=lambda item: (item["kind"] != "INFANTRY", str(item["unit_id"])),
        )
        return candidates[0] if candidates else None

    def _payload(self, unit: dict[str, Any], runner: MatchRunner) -> dict[str, Any]:
        """인간 명령 봉투. `formation_id`를 채워 두면 AI 지원(`override_alignment`)을 같은 제대로
        셀 수 있다 — 비워 두면 "지원"의 기준이 사라져 그 개입은 비율에서 빠진다."""
        base: dict[str, Any] = {
            "unit_id": unit["unit_id"],
            "formation_id": self._formation_of(unit["unit_id"], runner),
        }
        sector = unit["sector"]
        if self.kind == "defend":
            return {
                **base,
                "kind": "defend",
                "sector": {"x": sector.x, "y": sector.y},
                "posture": "HASTY",
            }
        return {**base, "kind": "hold"}

    @staticmethod
    def _formation_of(unit_id: str, runner: MatchRunner) -> str | None:
        for formation in runner.world.formations:
            if unit_id in formation.unit_ids:
                return formation.formation_id
        return None

    @property
    def summary(self) -> list[dict[str, Any]]:
        return [attempt.model_dump(mode="json") for attempt in self.attempts]
