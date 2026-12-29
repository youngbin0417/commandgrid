"""아카이브·승격·롤백 — 세대를 지우지 않고 포인터만 옮긴다 (설계 §10.7, P4-8).

세 가지를 지킨다.

- **세대는 되돌릴 수 있다**(I-9). 승격은 `pointer.json` 교체이고 이전 세대 디렉터리는 남는다.
  롤백도 포인터만 되돌린다 — **이미 치른 교전·비용·결과는 되돌아가지 않는다**(§10.7).
- **아카이브 교체는 결정적이다**. 기술자는 `(cost_usd_micro_bin, mission_success_bin)` 6x6
  로그 빈이고, 비교 순서는 `(게이트 통과, 임무 성공률, -비용, bundle_hash)`다 — 같은 시즌을 두 번
  돌리면 같은 자리가 바뀐다(§10.7).
- **승격은 게이트 증거를 요구한다**(N-24). `gate.json`이 `promotable = false`면 승격하지 않는다.
  증거는 **그 후보의 그 번들·그 시즌 실행**에 묶인다 — 후보·번들·`bundle_hash`가 다르면 거부하고,
  `provider_mode`가 `real`이 아니면 승격하지 않는다(#27, #38 — 시즌 해시 대조). 사람 승인은 CLI를
  부르는 사람이 한다(SD-6) — 코드는 그 자리를 열어 두기만 한다.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from .bundle import (
    Bundle,
    current_generation,
    generations_dir,
    list_generations,
    load_bundle,
    parse_generation,
    read_pointer,
    routing_margin_problems,
    write_pointer,
)
from .season import stored_result_hashes

#: `archive.json` 스키마 이름.
ARCHIVE_SCHEMA: Final[str] = "archive-v1"
#: 로그 빈 수 — `(cost, mission_success)` 각 6칸(§10.7).
BINS: Final[int] = 6
#: 비용 빈의 기준 배수 — 2^n µUSD(0, 1, 2, 4, 8, 16 …)로 접는다.
COST_BIN_BASE: Final[int] = 1


class ArchiveError(RuntimeError):
    """아카이브·승격 계약 위반(게이트 미통과 승격, 없는 세대 롤백)."""


class PromotionEvidence(Protocol):
    """승격에 필요한 최소 증거 — `gate.json`을 다시 읽어도 같은 판정을 쓴다(N-24).

    **증거는 그 후보·그 번들·그 시즌 실행의 것이다**(#27, #38). 후보 이름·번들 id·번들 지문·
    제공자 모드·시즌 스펙/결과 해시가 함께 있어야 다른 후보·다른 시즌·재실행 전 번들의
    `gate.json`으로 포인터를 옮길 수 없다.
    """

    @property
    def candidate(self) -> str: ...

    @property
    def bundle_id(self) -> str: ...

    @property
    def bundle_hash(self) -> str: ...

    @property
    def provider_mode(self) -> str: ...

    @property
    def season_id(self) -> str: ...

    @property
    def season_spec_hash(self) -> str: ...

    @property
    def season_result_hash(self) -> str: ...

    @property
    def promotable(self) -> bool: ...

    def failed_ids(self) -> tuple[str, ...]: ...


def log_bin(value: int, *, maximum: int | None = None) -> int:
    """정수 → 0..BINS-1 로그 빈. `maximum`이 있으면 선형 빈이다.

    비용처럼 몇 자리수씩 벌어지는 값은 로그로 접어야 싼 쪽이 한 칸에 뭉치지 않는다.
    성공률처럼 0..1000에 고르게 퍼진 값은 선형 6칸이 맞다.
    """
    if maximum is not None:
        if maximum <= 0:
            return 0
        step = max(1, (maximum + BINS - 1) // BINS)
        return max(0, min(BINS - 1, value // step))
    if value <= 0:
        return 0
    index = 0
    threshold = COST_BIN_BASE
    while value >= threshold * 2 and index < BINS - 1:
        threshold *= 2
        index += 1
    return index


@dataclass(frozen=True)
class ArchiveEntry:
    """아카이브 한 칸 — 후보 하나의 성적과 지문."""

    candidate: str
    generation: int
    bundle_hash: str
    promotable: bool
    mission_success_rate: float | None
    cost_usd_micro_per_match: int | None
    season_id: str

    @property
    def descriptor(self) -> tuple[int, int]:
        cost_bin = log_bin(self.cost_usd_micro_per_match or 0)
        success_bin = log_bin(round((self.mission_success_rate or 0.0) * 1000), maximum=1000)
        return (cost_bin, success_bin)

    def sort_key(self) -> tuple[int, float, int, str]:
        """교체 순서(§10.7) — 게이트 통과, 임무 성공률, -비용, 지문. 사전순 비교다."""
        return (
            1 if self.promotable else 0,
            round(self.mission_success_rate or 0.0, 4),
            -(self.cost_usd_micro_per_match or 0),
            self.bundle_hash,
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "candidate": self.candidate,
            "generation": self.generation,
            "bundle_hash": self.bundle_hash,
            "promotable": self.promotable,
            "mission_success_rate": self.mission_success_rate,
            "cost_usd_micro_per_match": self.cost_usd_micro_per_match,
            "season_id": self.season_id,
            "descriptor": list(self.descriptor),
        }


def entry_for(
    bundle: Bundle,
    report: PromotionEvidence,
    *,
    mission_success_rate: float | None,
    cost_usd_micro_per_match: int | None,
) -> ArchiveEntry:
    return ArchiveEntry(
        candidate=bundle.generation_name,
        generation=bundle.generation,
        bundle_hash=bundle.bundle_hash,
        promotable=report.promotable,
        mission_success_rate=mission_success_rate,
        cost_usd_micro_per_match=cost_usd_micro_per_match,
        season_id=report.season_id,
    )


def record(directory: Path | str, entries: list[ArchiveEntry]) -> Path:
    """`archive.json` — 같은 자리(기술자)에는 **더 나은 쪽**만 남는다(결정적 교체)."""
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    cells: dict[tuple[int, int], ArchiveEntry] = {}
    for entry in entries:
        key = entry.descriptor
        current = cells.get(key)
        if current is None or entry.sort_key() > current.sort_key():
            cells[key] = entry
    path = root / "archive.json"
    path.write_text(
        json.dumps(
            {
                "schema": ARCHIVE_SCHEMA,
                "bins": BINS,
                "cells": [
                    {**entry.as_dict(), "descriptor": list(key)}
                    for key, entry in sorted(cells.items())
                ],
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# 승격·롤백
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PointerMove:
    """포인터 이동 결과 — 승격·롤백 모두 같은 모양으로 보고한다."""

    bundle_id: str
    action: str
    from_generation: str | None
    to_generation: str
    pointer_path: Path
    releases_path: Path

    def as_dict(self) -> dict[str, Any]:
        return {
            "bundle_id": self.bundle_id,
            "action": self.action,
            "from": self.from_generation,
            "to": self.to_generation,
            "pointer": str(self.pointer_path),
            "releases": str(self.releases_path),
        }


def _releases_line(bundle: Bundle, *, action: str, previous: str | None, note: str) -> str:
    source = "-" if previous is None else previous
    return (
        f"- {action}: {bundle.generation_name} <- {source} | {note} "
        f"| generation {bundle.generation} | bundle_hash {bundle.bundle_hash}\n"
    )


def promote(
    agents_root: Path | str,
    bundle_id: str,
    candidate: str,
    report: PromotionEvidence,
    *,
    season_dir: Path | str,
    note: str = "",
    allow_non_real: bool = False,
) -> PointerMove:
    """후보를 승격한다 — 게이트 증거가 **그 후보·그 번들·그 시즌 실행의 것**이어야 한다(N-24, SD-6).

    증거 바인딩을 강제한다(#27, #38): 증거의 `candidate`·`bundle_id`·`bundle_hash`가 승격 대상과
    같아야 하고, 증거의 `season_spec_hash`·`season_result_hash`가 `season_dir / "season.json"`에서
    다시 계산한 값과 같아야 한다. 시즌을 다시 돌리거나 시나리오·시드·앵커를 바꿔 `season.json`이
    갱신되면 옛 `gate.json`은 자동으로 stale이 되고, 해시 필드가 없는 옛 증거나 `season.json`이
    없거나 손상된 경우도 거부한다(§3 "증거 없음 ≠ 통과").
    `provider_mode`가 `real`이어야 한다 — fixture(룰봇) 시즌의 성공은 성능이 아니므로(I-10) 승격
    근거가 될 수 없다. `allow_non_real=True`는 포인터 기계장치만 시험하는 테스트가 쓰는 **명시적
    옵트인**이고, CLI는 이 자리를 열지 않는다.
    """
    root = Path(agents_root) / bundle_id
    path = generations_dir(root) / candidate
    if not path.is_dir():
        raise ArchiveError(f"candidate not found: {path}")
    if report.candidate != candidate:
        raise ArchiveError(
            f"evidence is for candidate {report.candidate!r}, not {candidate!r} — "
            "gate.json must come from this candidate's own season"
        )
    if report.bundle_id != bundle_id:
        raise ArchiveError(f"evidence is for bundle {report.bundle_id!r}, not {bundle_id!r}")
    if not report.promotable:
        failed = ", ".join(report.failed_ids())
        raise ArchiveError(
            f"refusing to promote {candidate}: gate is not promotable ({failed or 'truncated'})"
        )
    bundle = load_bundle(path)
    if bundle.bundle_id != bundle_id:
        raise ArchiveError(
            f"candidate {candidate} declares bundle {bundle.bundle_id!r}, not {bundle_id!r}"
        )
    if report.bundle_hash != bundle.bundle_hash:
        raise ArchiveError(
            f"evidence is for bundle_hash {report.bundle_hash!r}, but {candidate} is "
            f"{bundle.bundle_hash!r} — the candidate was rebuilt after the gate ran"
        )
    if not report.season_spec_hash or not report.season_result_hash:
        raise ArchiveError(
            f"refusing to promote {candidate}: gate.json has no season hash binding "
            "(stale or legacy evidence — rerun `cg opeval gate`)"
        )
    season_file = Path(season_dir) / "season.json"
    try:
        spec_hash, result_hash = stored_result_hashes(season_file)
    except (OSError, ValueError) as exc:
        raise ArchiveError(
            f"refusing to promote {candidate}: cannot verify season.json at {season_file} ({exc})"
        ) from exc
    if report.season_spec_hash != spec_hash or report.season_result_hash != result_hash:
        raise ArchiveError(
            f"refusing to promote {candidate}: stale gate.json — season.json spec or result "
            "changed since the gate ran (season rerun or scenario/seed/anchor change)"
        )
    starved = routing_margin_problems(bundle.manifest)
    if starved:
        raise ArchiveError(f"refusing to promote {candidate}: " + "; ".join(starved))
    if report.provider_mode != "real" and not allow_non_real:
        raise ArchiveError(
            f"refusing to promote {candidate}: gate ran in provider_mode "
            f"{report.provider_mode!r} — only real evidence promotes (I-10)"
        )
    previous = current_generation(root)
    pointer = write_pointer(root, bundle=bundle, action="promote", previous=previous)
    releases = _append_release(
        root,
        _releases_line(
            bundle,
            action="promote",
            previous=None if previous is None else previous.name,
            note=note or f"season {report.season_id} gate pass ({report.provider_mode})",
        ),
    )
    return PointerMove(
        bundle_id=bundle_id,
        action="promote",
        from_generation=None if previous is None else previous.name,
        to_generation=bundle.generation_name,
        pointer_path=pointer,
        releases_path=releases,
    )


def rollback(agents_root: Path | str, bundle_id: str, *, to: str) -> PointerMove:
    """포인터만 되돌린다(§10.7). 교전·비용·결과는 남는다."""
    root = Path(agents_root) / bundle_id
    ref = parse_generation(to)
    if ref is None:
        raise ArchiveError(f"invalid generation name {to!r} (expected g003)")
    path = generations_dir(root) / ref.name
    if not path.is_dir():
        raise ArchiveError(f"generation not found: {path}")
    bundle = load_bundle(path)
    previous = current_generation(root)
    pointer = write_pointer(root, bundle=bundle, action="rollback", previous=previous)
    releases = _append_release(
        root,
        _releases_line(
            bundle,
            action="rollback",
            previous=None if previous is None else previous.name,
            note="pointer only — engagements and costs are not undone",
        ),
    )
    return PointerMove(
        bundle_id=bundle_id,
        action="rollback",
        from_generation=None if previous is None else previous.name,
        to_generation=bundle.generation_name,
        pointer_path=pointer,
        releases_path=releases,
    )


def _append_release(root: Path, line: str) -> Path:
    path = root / "releases.md"
    header = "# releases — 세대 이력 (§10.7)\n\n날짜는 git 커밋이 남긴다.\n"
    existing = path.read_text(encoding="utf-8") if path.is_file() else header
    if not existing.endswith("\n"):
        existing += "\n"
    path.write_text(existing + line, encoding="utf-8")
    return path


def pointer_history(agents_root: Path | str, bundle_id: str) -> list[dict[str, Any]]:
    """포인터 이력(테스트·CLI 확인용)."""
    pointer = read_pointer(Path(agents_root) / bundle_id)
    if pointer is None:
        return []
    history = pointer.get("history")
    return [dict(row) for row in history] if isinstance(history, list) else []


def candidates(agents_root: Path | str, bundle_id: str) -> list[str]:
    """번들 디렉터리의 후보 세대 이름들(`g004-cand-2`)."""
    root = Path(agents_root) / bundle_id
    return [ref.name for ref in list_generations(root) if ref.is_candidate]
