"""`world.ontology` 원문 접근 경계 — 설계 §5.4의 화이트리스트를 AST로 고정한다.

카탈로그 원문을 읽는 곳이 늘어나는 것은 핫패스가 다시 카탈로그를 만지기 시작한다는 신호다.
리뷰로는 막을 수 없으므로 `.ontology` 속성 접근을 AST로 전부 모아 허용 경로 밖을 실패로 고정한다.
bake 가드(`tests/determinism/test_bake_guard.py`)가 **실행 중 조회**를 막는다면, 이 테스트는
**코드가 원문을 읽도록 쓰여 있는 것**을 막는다.
"""

from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src" / "commandgrid"

#: 경계 계층 — 카탈로그 원문을 읽어도 되는 디렉토리(설계 §5.4).
ALLOWED_DIRS: tuple[str, ...] = ("agents/", "harness/", "server/", "scenarios/")

#: `core/` 안에서 원문을 만지는 세 파일. 핫패스가 아니라 **전달·바인딩**이다.
ALLOWED_CORE: frozenset[str] = frozenset(
    {
        "core/world.py",  # 상태 필드·bake 바인딩·지문
        "core/snapshot.py",  # 프롬프트 경계로 전달만(직렬화 제외)
        "core/orders.py",  # `baked`가 없을 때 1회 지연 bake
    }
)

#: 원문을 절대 읽지 않는 핫패스 모듈.
HOT_PATH: tuple[str, ...] = (
    "core/tick.py",
    "core/units.py",
    "core/air.py",
    "core/comms.py",
    "core/supply.py",
)


def _accesses(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "ontology"
    )


def _allowed(rel: str) -> bool:
    return rel in ALLOWED_CORE or rel.startswith(ALLOWED_DIRS)


def test_catalog_original_is_read_only_at_the_boundary() -> None:
    offenders: list[str] = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if _allowed(rel):
            continue
        offenders.extend(f"{rel}:{lineno}" for lineno in _accesses(path))
    assert offenders == [], offenders


def test_hot_path_modules_never_read_the_catalog_original() -> None:
    for rel in HOT_PATH:
        assert _accesses(SRC / rel) == [], rel


def test_detector_sees_the_known_boundary_accesses() -> None:
    """탐지기가 실제 코드에서 동작한다 — 허용 경로에 접근이 있다는 것이 탐지기의 증거다."""
    assert _accesses(SRC / "core/snapshot.py")
    assert _accesses(SRC / "core/world.py")
