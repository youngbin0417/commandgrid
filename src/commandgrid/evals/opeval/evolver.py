"""진화 한 걸음 — 시즌 증거 → 리플렉터 → 후보 세대 (설계 §10.1 `diagnose → propose → build`, P4-8).

루프의 앞 세 칸을 잇는다.

```text
  시즌의 최종 rung 교전 (참가자 진영 투영만, I-6)
        │  projection.write_projections      orders.{SIDE}·events.{SIDE}
        ▼
  reflector.reflect                          failure_class + proposals
        │  proposals.jsonl
        ▼
  bundle.apply_proposals                     g{N+1}-cand-1 (적용 또는 거부)
        ▼
  [gate]  ← 후보를 시즌에 다시 넣어 G-1~G-11로 판정한다
```

**진단은 대표 트레이스 하나로 한다.** 교전마다 리플렉터를 돌려 분류·제안을 모으되, 후보는
증거가 가장 많은 트레이스 하나에서 만든다(`learnable` → `findings` → `match_id` 순, 결정적).
여러 교전의 행을 이어 붙여 하나의 트레이스로 만들면 틱 구간이 겹쳐 창(window) 계산이 깨진다 —
증거를 부풀리는 대신 어느 교전에서 나온 제안인지 밝힌다. 모든 교전의 진단 요약은
`reflections.json`에 남는다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from .bundle import (
    Bundle,
    CandidateBuild,
    ProposalRejected,
    apply_proposals,
    bundle_context,
)
from .projection import write_projections
from .reflector import Reflection, RunTraceSource, load_side_trace, reflect
from .season import EngagementRow

#: 진화 산출물 스키마 이름.
EVOLUTION_SCHEMA: Final[str] = "evolution-v1"


@dataclass(frozen=True)
class Evolution:
    """한 번의 진화 — 진단 요약·제안 파일·후보 세대."""

    bundle_id: str
    generation: int
    reflections: tuple[dict[str, Any], ...]
    representative: str
    proposals: tuple[Mapping[str, Any], ...]
    proposals_path: Path
    candidates: tuple[CandidateBuild, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema": EVOLUTION_SCHEMA,
            "bundle_id": self.bundle_id,
            "from_generation": self.generation,
            "representative": self.representative,
            "reflections": list(self.reflections),
            "proposals": [dict(row) for row in self.proposals],
            "candidates": [build.as_dict() for build in self.candidates],
        }


def reflect_rows(
    runs_root: Path | str, rows: Sequence[EngagementRow], *, side_of: str = "entrant"
) -> tuple[tuple[dict[str, Any], ...], Reflection | None, str]:
    """교전들 → (진단 요약, 대표 반영, 대표 match_id). 진영 투영을 먼저 쓴다(I-6)."""
    root = Path(runs_root)
    summaries: list[dict[str, Any]] = []
    reflections: list[tuple[EngagementRow, Reflection]] = []
    for row in rows:
        run_dir = root / row.match_id
        if not run_dir.is_dir():
            continue
        side = row.entrant_side if side_of == "entrant" else row.anchor_side
        write_projections(run_dir, sides=(side,))
        trace = load_side_trace(RunTraceSource(run_dir, side), side)
        reflection = reflect(trace)
        summaries.append({**reflection.summary(), "representative": False})
        reflections.append((row, reflection))
    if not reflections:
        return tuple(summaries), None, ""
    # 대표: 학습 가능한 분류 → 분류 → 제안 → match_id 순(결정적). 분류가 없어도 상태 연산
    # (M-4·M-9·R-4·R-5)이 제안을 낼 수 있으므로 제안 수를 함께 본다.
    ranked = sorted(
        reflections,
        key=lambda item: (
            -len([finding for finding in item[1].findings if finding.learnable]),
            -len(item[1].findings),
            -len(item[1].proposals),
            item[0].match_id,
        ),
    )
    chosen_row, chosen = ranked[0]
    summaries = [
        {**summary, "representative": summary.get("match_id") == chosen.match_id}
        for summary in summaries
    ]
    return tuple(summaries), chosen, chosen_row.match_id


def evolve(
    bundle: Bundle,
    *,
    runs_root: Path | str,
    out_dir: Path | str,
    rows: Sequence[EngagementRow],
    candidates: int = 1,
) -> Evolution:
    """진단 → 제안 → 후보 세대. 적용되지 않은 제안은 이유와 함께 남는다."""
    summaries, reflection, representative = reflect_rows(runs_root, rows)
    root = Path(out_dir)
    generation_dir = root / "generations" / bundle.generation_name
    generation_dir.mkdir(parents=True, exist_ok=True)
    proposals: tuple[Mapping[str, Any], ...] = () if reflection is None else reflection.proposals
    proposals_path = generation_dir / "proposals.jsonl"
    proposals_path.write_text(
        "".join(
            json.dumps(dict(row), ensure_ascii=False, sort_keys=True) + "\n" for row in proposals
        ),
        encoding="utf-8",
    )
    (generation_dir / "reflections.json").write_text(
        json.dumps(
            {
                "schema": EVOLUTION_SCHEMA,
                "bundle_id": bundle.bundle_id,
                "generation": bundle.generation,
                "context": _context_summary(bundle),
                "reflections": list(summaries),
                "digest": None if reflection is None else reflection.digest(),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    builds: list[CandidateBuild] = []
    count = max(0, candidates)
    start = _first_free_index(bundle, count)
    for index in range(start, start + count):
        try:
            builds.append(apply_proposals(bundle, proposals, index=index))
        except ProposalRejected as exc:  # pragma: no cover - apply는 거부를 모아 돌려준다
            raise ProposalRejected(str(exc)) from exc
    return Evolution(
        bundle_id=bundle.bundle_id,
        generation=bundle.generation,
        reflections=summaries,
        representative=representative,
        proposals=proposals,
        proposals_path=proposals_path,
        candidates=tuple(builds),
    )


def _first_free_index(bundle: Bundle, candidates: int) -> int:
    """이미 있는 후보 세대를 덮어쓰지 않는 첫 번호 — 세대는 지우지 않는다(I-9).

    fixture 데모로 만든 `g001-cand-1` 같은 기존 증거가 그 자리에 있으면 `g001-cand-2`로
    건너뛴다. 덮어쓰면 그 후보로 낸 `gate.json`·`archive.json`이 가리키는 `bundle_hash`가
    사라져 증거가 재현 불가능해진다.
    """
    base = bundle.path.parent
    need = max(1, candidates)
    index = 1
    while True:
        names = [
            base / f"g{bundle.generation + 1:03d}-cand-{index + offset}" for offset in range(need)
        ]
        if not any(path.exists() for path in names):
            return index
        index += 1


def _context_summary(bundle: Bundle) -> dict[str, Any]:
    context = bundle_context(bundle)
    return {
        "bundle_id": context.bundle_id,
        "generation": context.generation,
        "cadence_ticks": context.cadence_ticks,
        "tiers": list(context.tiers),
        "max_orders": context.max_orders,
        "approval_policy": context.approval_policy,
        "sections": dict(sorted(context.sections.items())),
    }
