"""진영별 투영 — `orders.{SIDE}.jsonl`·`events.{SIDE}.jsonl` (설계 §10.2, I-6).

리플렉터는 **진영별 투영만** 읽는다(경로 화이트리스트). 그런데 하네스는 교전 전체의
`replay/orders.jsonl`·`replay/events.jsonl`만 남긴다 — 전체 로그를 진영별로 자르는 일은 분석
계층(여기)의 몫이다. 하네스·코어는 그대로 둔다(코어 0줄, `golden/*` 불변).

투영 규칙은 하나다: **그 진영의 행만**. `side`가 없는 중립 사건(예: 지형·위상 변화)도 넣지
않는다 — 중립 사건의 요약문이 상대의 손실을 서술할 수 있고, 그러면 격리가 문장으로 새어 나간다.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, Final

from ...core.ids import Side

#: 하네스가 남기는 전체 로그의 위치(읽기 전용).
ORDERS_FILE: Final[str] = "replay/orders.jsonl"
EVENTS_FILE: Final[str] = "replay/events.jsonl"


def _rows(path: Path) -> tuple[dict[str, Any], ...]:
    if not path.is_file():
        return ()
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if text:
            rows.append(json.loads(text))
    return tuple(rows)


def order_rows(orders: Iterable[Mapping[str, Any]], side: Side) -> tuple[dict[str, Any], ...]:
    """전체 `orders.jsonl` 행 → 그 진영의 명령 행. `order.side`로 가른다."""
    out: list[dict[str, Any]] = []
    for row in orders:
        order = row.get("order")
        block: Mapping[str, Any] = order if isinstance(order, Mapping) else {}
        if block.get("side") == side:
            out.append(dict(row))
    return tuple(out)


def event_rows(events: Iterable[Mapping[str, Any]], side: Side) -> tuple[dict[str, Any], ...]:
    """전체 `events.jsonl` 행 → 그 진영의 사건 행. `side`가 없는 사건은 넣지 않는다."""
    return tuple(dict(row) for row in events if row.get("side") == side)


def write_projections(
    run_dir: Path | str, *, sides: tuple[Side, ...] = ("BLUE", "RED")
) -> dict[str, Path]:
    """`runs/{id}/` 하나에 진영 투영 4개를 쓴다(리플렉터 입력, §10.2)."""
    root = Path(run_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"run directory not found: {root}")
    orders = _rows(root / ORDERS_FILE)
    events = _rows(root / EVENTS_FILE)
    written: dict[str, Path] = {}
    for side in sides:
        for name, rows in (
            (f"orders.{side}.jsonl", order_rows(orders, side)),
            (f"events.{side}.jsonl", event_rows(events, side)),
        ):
            path = root / name
            path.write_text(
                "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows),
                encoding="utf-8",
            )
            written[name] = path
    return written
