"""리플레이 검증 — 명령·잠금 로그로 같은 해시 체인에 도달하는지 확인한다 (SPEC §5.4, P1-7).

리플레이의 소스는 `runs/{id}/`의 아티팩트다:

- `replay/orders.jsonl` — 수락된 명령(판정 사유 포함).
  거부된 명령은 상태를 바꾸지 않으므로 건너뛴다.
- `replay/locks.jsonl` — 인간 개입 잠금 전이. 잠금은 세계 상태에 들어가므로 해시에 영향을 준다.
- `replay/hashes.json` — 100틱마다의 기준 해시.

첫 불일치 틱·해시를 그대로 돌려준다. 기준을 낮추지 않는다(AGENTS §10.3).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..core.orders import Order, parse_order
from ..core.tick import step
from ..core.units import HumanLock
from .artifacts import ArtifactStore
from .runner import MatchConfig


@dataclass(frozen=True)
class ReplayVerification:
    ok: bool
    checked_hashes: int
    ticks: int
    first_mismatch_tick: int | None
    expected: str | None
    actual: str | None
    reason: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "checked_hashes": self.checked_hashes,
            "ticks": self.ticks,
            "first_mismatch_tick": self.first_mismatch_tick,
            "expected": self.expected,
            "actual": self.actual,
            "reason": self.reason,
        }


def verify_replay(store: ArtifactStore) -> ReplayVerification:
    manifest = store.read_json("manifest.json")
    hashes = store.read_hashes()
    config = MatchConfig(
        match_id=str(manifest["match_id"]),
        scenario=str(manifest["scenario_id"]),
        seed=int(manifest["seed"]),
        time_limit_ticks=int(manifest.get("time_limit_ticks", 27_000)),
        beachhead_ticks=int(manifest.get("beachhead_ticks", 6_000)),
        record=False,
    )
    world = config.to_world()

    entries: dict[int, str] = {
        int(entry["tick"]): str(entry["hash"]) for entry in hashes.get("entries", [])
    }
    final: dict[str, Any] = hashes.get("final", {})
    final_tick = int(final.get("tick", 0))
    final_hash = None if not final else str(final.get("hash"))

    orders_by_tick: dict[int, list[Order]] = {}
    for row in store.read_orders():
        if row.get("status") != "ACCEPT":
            continue
        orders_by_tick.setdefault(int(row["tick"]), []).append(parse_order(row["order"]))
    locks_by_tick: dict[int, tuple[HumanLock, ...]] = {}
    for row in store.read_locks():
        locks_by_tick[int(row["tick"])] = tuple(
            HumanLock.model_validate(lock) for lock in row.get("locks", [])
        )

    checked = 0
    for tick in range(final_tick):
        locks = locks_by_tick.get(tick)
        if locks is not None:
            world = world.model_copy(update={"human_locks": locks})
        world = step(world, orders_by_tick.get(tick, []))
        expected = entries.get(world.tick)
        if expected is None:
            continue
        checked += 1
        actual = world.state_hash()
        if actual != expected:
            return ReplayVerification(
                ok=False,
                checked_hashes=checked,
                ticks=world.tick,
                first_mismatch_tick=world.tick,
                expected=expected,
                actual=actual,
                reason="state hash mismatch",
            )

    if final_hash is not None:
        checked += 1
        actual = world.state_hash()
        if world.tick != final_tick or actual != final_hash:
            return ReplayVerification(
                ok=False,
                checked_hashes=checked,
                ticks=world.tick,
                first_mismatch_tick=world.tick,
                expected=final_hash,
                actual=actual,
                reason="final state hash mismatch",
            )

    return ReplayVerification(
        ok=True,
        checked_hashes=checked,
        ticks=world.tick,
        first_mismatch_tick=None,
        expected=None,
        actual=None,
        reason="hash chain matches",
    )
