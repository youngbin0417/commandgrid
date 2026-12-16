"""아티팩트 검증 — 라우팅 조인과 신용 재계산 (P4-4, 설계 §8.6·§9.6).

두 가지를 증명한다.

- **조인 무결성**(`verify_routing`): `routing.jsonl`의 행이 `orders.jsonl`·`credit.{SIDE}.jsonl`과
  실제로 이어진다. 행 수·`decision_seq` 단조성·`order_ids` 실재·`chosen_tier="none"`의 빈 명령·
  여유 항등식(`deadline - prior - safety`)·티어 일치.
- **신용은 아티팩트에서 유도된다**(`recompute_credit`): 저장된 명령·라우팅 행으로 교전을 **다시
  재생**해 `credit.{SIDE}.jsonl`을 다시 계산하고, 저장된 파일과 **바이트 단위로 비교**한다. P4-5가
  "결정 로그가 없으면 재생이 창을 열 수 없다"며 미뤄 둔 재계산 경로가, `routing.jsonl`이 생긴 지금
  실제로 돌아간다는 증거다.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Final

from ..core.ids import Side
from .artifacts import ArtifactStore
from .budget import SIDES
from .credit import CreditBook, DecisionInput
from .replay import ReplayPlayer, load_timeline

#: 진단에 남기는 문제 수 상한 — 한 파일이 깨지면 수만 줄을 쏟지 않는다.
PROBLEM_LIMIT: Final[int] = 20


@dataclass(frozen=True)
class RoutingVerification:
    """`routing.jsonl` 검증 결과. `problems`가 비어야 `ok`다."""

    ok: bool
    rows: int
    decisions: Mapping[str, int]
    problems: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rows": self.rows,
            "decisions": dict(self.decisions),
            "problems": list(self.problems),
        }


def _jsonl(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def verify_routing(store: ArtifactStore) -> RoutingVerification:
    """라우팅 행·명령·신용 행의 조인을 검사한다(부록 B·§8.6)."""
    rows = store.read_routing()
    problems: list[str] = []
    decisions: dict[str, int] = {}
    if not rows:
        manifest_routing = store.read_json("manifest.json").get("routing") or {}
        if manifest_routing.get("enabled", False):
            problems.append("routing.jsonl is missing although routing was enabled")
        return RoutingVerification(not problems, 0, decisions, tuple(problems))

    order_keys = {
        (row["tick"], row["order"]["side"], row["order"]["order_id"]) for row in store.read_orders()
    }
    credit: dict[str, dict[int, dict[str, Any]]] = {
        side: {int(row["decision_seq"]): row for row in _jsonl(store.read_credit(side))}
        for side in SIDES
    }
    seen: dict[tuple[str, str], int] = {}
    for row in rows:
        side = str(row["side"])
        seat = str(row["seat_id"])
        seq = int(row["decision_seq"])
        decisions[side] = decisions.get(side, 0) + 1
        if seq <= seen.get((side, seat), -1):
            problems.append(f"{side}:{seat} decision_seq not increasing at {seq}")
        seen[(side, seat)] = seq
        if row["chosen_tier"] == "none" and row["order_ids"]:
            problems.append(f"{side}#{seq}: chosen_tier=none but order_ids is not empty")
        for order_id in row["order_ids"]:
            if (row["tick"], side, order_id) not in order_keys:
                problems.append(f"{side}#{seq}: order {order_id} at tick {row['tick']} is missing")
        margin = int(row["deadline_ms"]) - int(row["prior_p95_ms"]) - int(row["safety_ms"])
        if row["chosen_tier"] != "none" and int(row["deadline_margin_ms"]) != margin:
            problems.append(
                f"{side}#{seq}: deadline_margin_ms {row['deadline_margin_ms']} != {margin}"
            )
        known = credit.get(side, {}).get(seq)
        if known is None:
            problems.append(f"{side}#{seq}: no credit row for this decision")
        elif known["tier"] != row["chosen_tier"]:
            problems.append(
                f"{side}#{seq}: credit tier {known['tier']} != routing {row['chosen_tier']}"
            )
    for side in SIDES:
        if len(credit.get(side, {})) != decisions.get(side, 0):
            problems.append(
                f"{side}: {len(credit.get(side, {}))} credit rows vs "
                f"{decisions.get(side, 0)} routing rows"
            )
    return RoutingVerification(not problems, len(rows), decisions, tuple(problems[:PROBLEM_LIMIT]))


@dataclass(frozen=True)
class CreditRecheck:
    """재계산 결과. `mismatched`는 진영 → 첫 불일치 설명(없으면 `None`)이다."""

    ok: bool
    rows: Mapping[str, int]
    mismatched: Mapping[str, str | None]
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rows": dict(self.rows),
            "mismatched": {side: value for side, value in self.mismatched.items()},
            "reason": self.reason,
        }


def _decision_input(
    row: Mapping[str, Any], tick: int, orders: list[dict[str, Any]]
) -> DecisionInput:
    """라우팅 행 + 명령 행 → 신용 장부 입력. 판정(수락/거부)은 `orders.jsonl`에서 센다."""
    rejected: dict[str, int] = {}
    accepted = 0
    for item in orders:
        if item.get("status") == "ACCEPT":
            accepted += 1
        else:
            reason = str(item.get("reason") or "UNKNOWN")
            rejected[reason] = rejected.get(reason, 0) + 1
    budget = row.get("prompt_budget") or {}
    return DecisionInput(
        side=row["side"],
        seat_id=str(row["seat_id"]),
        role=str(row["role"]),
        decision_seq=int(row["decision_seq"]),
        tick=tick,
        status=row["outcome"],
        issued=len(orders),
        accepted=accepted,
        rejected_by_reason=rejected,
        order_ids=tuple(item["order"]["order_id"] for item in orders),
        prompt_tokens=int(budget.get("estimated_tokens", 0)),
        prompt_trims=tuple(budget.get("trims", ())),
        prompt_over_cap=bool(budget.get("over_cap", False)),
        tokens_in=int(row["tokens_in"]),
        tokens_out=int(row["tokens_out"]),
        cached_tokens_in=int(row["cached_tokens_in"]),
        cost_usd_micro=int(row["cost_usd_micro"]),
        fallback=bool(row["fallback"]),
        tier=str(row["chosen_tier"]),
        deadline_margin_ms=int(row["deadline_margin_ms"]),
        approval_required=bool(row.get("approval_required", False)),
        approval_held=int(row.get("approval_held", 0)),
    )


def recompute_credit(store: ArtifactStore) -> CreditRecheck:
    """`routing.jsonl` + `orders.jsonl` + 리플레이로 신용을 다시 계산해 저장본과 비교한다(§9.6)."""
    routing = store.read_routing()
    if not routing:
        return CreditRecheck(
            ok=False,
            rows={},
            mismatched={},
            reason="routing.jsonl is missing — windows cannot open",
        )
    timeline = load_timeline(store)
    orders_by_decision: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in store.read_orders():
        seq = row.get("decision_seq")
        side = row.get("decision_side")
        if seq is None or side is None:
            continue
        orders_by_decision.setdefault((str(side), int(seq)), []).append(row)
    at_tick: dict[int, list[dict[str, Any]]] = {}
    for row in routing:
        at_tick.setdefault(int(row["tick"]), []).append(row)

    book = CreditBook(timeline.match_id)
    player = ReplayPlayer(store)
    for tick in range(0, timeline.final_tick + 1):
        book.observe(player.world_at(tick))
        for row in at_tick.get(tick, []):
            orders = orders_by_decision.get((str(row["side"]), int(row["decision_seq"])), [])
            book.record(_decision_input(row, tick, orders))
    book.finalize()

    mismatched: dict[str, str | None] = {}
    rows: dict[str, int] = {}
    for side in SIDES:
        recomputed = book.jsonl(side)
        stored = store.read_credit(side)
        rows[side] = len(book.records(side))
        if recomputed == stored:
            mismatched[side] = None
            continue
        first = _first_difference(recomputed, stored)
        mismatched[side] = f"first differing line {first}"
    ok = all(value is None for value in mismatched.values())
    return CreditRecheck(
        ok=ok,
        rows=rows,
        mismatched=mismatched,
        reason="recomputed credit matches the stored bytes" if ok else "credit mismatch",
    )


def _first_difference(recomputed: str, stored: str) -> int:
    left = recomputed.splitlines()
    right = stored.splitlines()
    for index in range(max(len(left), len(right))):
        a = left[index] if index < len(left) else "<missing>"
        b = right[index] if index < len(right) else "<missing>"
        if a != b:
            return index + 1
    return 0


def routing_side(rows: list[dict[str, Any]], side: Side) -> list[dict[str, Any]]:
    """자기 진영 행만 — 리플렉터 경로의 격리 규칙과 같은 투영(§9.5)."""
    return [row for row in rows if row.get("side") == side]
