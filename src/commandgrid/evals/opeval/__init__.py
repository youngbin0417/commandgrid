"""작전 분석 계층(OPEVAL) — 시즌·평가표·진단·게이트·아카이브 (설계 §3.1·§10·§11, Phase 4).

- `bundle`: `bundle.toml`·플레이북·기억·세대 관리 — 검증·지문·하네스 설정 변환 (P4-8)
- `moe`: 작전 효과 벡터와 임무 성공 판정 (P4-8)
- `season`: 참가 편성 x 고정 앵커 x 짝 시드 x rung 실행 (P4-8)
- `table`: 평가표(`table.json`·`table.md`)와 `moe.json` (P4-8)
- `gate`: 승격 게이트 G-1~G-11 → `gate.json` (P4-8)
- `archive`: 아카이브 기술자·포인터·승격·롤백 (P4-8)
- `evolver`: 진단 → 제안 → 후보 세대 (P4-8)
- `projection`: 진영별 투영 파일(I-6) (P4-8)
- `reflector`: 진영별 투영 → 결정론 실패 분류 → 상한 강제 개선 제안 (P4-7)

이 패키지는 `harness`·`agents`·`core`를 읽을 수 있지만 **`server`는 읽지 않는다**(import-linter
계약: evals must not depend on the server). 서버가 evals를 부르는 방향만 있다.
"""

from __future__ import annotations

from .archive import (
    ArchiveEntry,
    ArchiveError,
    PointerMove,
    log_bin,
    promote,
    rollback,
)
from .bundle import (
    BUNDLE_SCHEMA,
    Bundle,
    BundleError,
    BundleManifest,
    CandidateBuild,
    apply_proposals,
    bundle_context,
    bundle_hash,
    current_generation,
    list_generations,
    load_bundle,
    resolve_bundle,
    side_spec,
    validate_bundle,
)
from .evolver import Evolution, evolve
from .gate import GATE_IDS, GateCheck, GateReport, GateVerdict, evaluate, load_verdict
from .moe import (
    MoeConfig,
    MoeError,
    MoeSampler,
    MoeValues,
    aggregate,
    load_moe_config,
)
from .projection import write_projections
from .reflector import (
    FAILURE_CLASSES,
    OPERATORS,
    BundleContext,
    Finding,
    IsolationError,
    MemoryTraceSource,
    Reflection,
    RunTraceSource,
    SideTrace,
    diagnose,
    load_side_trace,
    propose,
    reflect,
    reflect_run,
)
from .season import (
    CONTRACT_LADDER,
    EngagementRow,
    RungResult,
    SeasonError,
    SeasonResult,
    SeasonRunner,
    SeasonSpec,
    load_rows,
    write_result,
)
from .table import build_table, render_markdown, write_moe, write_table

__all__ = [
    "BUNDLE_SCHEMA",
    "CONTRACT_LADDER",
    "FAILURE_CLASSES",
    "GATE_IDS",
    "OPERATORS",
    "ArchiveEntry",
    "ArchiveError",
    "Bundle",
    "BundleContext",
    "BundleError",
    "BundleManifest",
    "CandidateBuild",
    "EngagementRow",
    "Evolution",
    "Finding",
    "GateCheck",
    "GateReport",
    "GateVerdict",
    "IsolationError",
    "MemoryTraceSource",
    "MoeConfig",
    "MoeError",
    "MoeSampler",
    "MoeValues",
    "PointerMove",
    "Reflection",
    "RunTraceSource",
    "RungResult",
    "SeasonError",
    "SeasonResult",
    "SeasonRunner",
    "SeasonSpec",
    "SideTrace",
    "aggregate",
    "apply_proposals",
    "build_table",
    "bundle_context",
    "bundle_hash",
    "current_generation",
    "diagnose",
    "evaluate",
    "evolve",
    "list_generations",
    "load_bundle",
    "load_moe_config",
    "load_rows",
    "load_side_trace",
    "load_verdict",
    "log_bin",
    "promote",
    "propose",
    "reflect",
    "reflect_run",
    "render_markdown",
    "resolve_bundle",
    "rollback",
    "side_spec",
    "validate_bundle",
    "write_moe",
    "write_projections",
    "write_result",
    "write_table",
]
