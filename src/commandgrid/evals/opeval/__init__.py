"""작전 분석 계층(OPEVAL) — 진단·제안·게이트·아카이브 (설계 §3.1·§10, Phase 4).

- `reflector`: 진영별 투영 → 결정론 실패 분류 → 상한 강제 개선 제안 (P4-7)
- `season`·`table`·`gate`·`archive`: P4-8에서 붙는다(시즌·평가표·앵커 게이트·아카이브)

이 패키지는 `harness`·`agents`·`core`를 읽을 수 있지만 **`server`는 읽지 않는다**(import-linter
계약: evals must not depend on the server). 서버가 evals를 부르는 방향만 있다.
"""

from __future__ import annotations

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

__all__ = [
    "FAILURE_CLASSES",
    "OPERATORS",
    "BundleContext",
    "Finding",
    "IsolationError",
    "MemoryTraceSource",
    "Reflection",
    "RunTraceSource",
    "SideTrace",
    "diagnose",
    "load_side_trace",
    "propose",
    "reflect",
    "reflect_run",
]
