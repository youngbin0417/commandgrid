"""리플레이 — 명령·잠금 로그로 상태를 재현하고 해시 체인과 대조한다 (SPEC §5.4, §7.4, P1-7).

리플레이의 소스는 `runs/{id}/`의 아티팩트다:

- `replay/orders.jsonl` — 수락된 명령(판정 사유 포함).
  거부된 명령은 상태를 바꾸지 않으므로 건너뛴다.
- `replay/locks.jsonl` — 인간 개입 잠금 전이. 잠금은 세계 상태에 들어가므로 해시에 영향을 준다.
- `replay/hashes.json` — 100틱마다의 기준 해시.

`load_timeline`이 아티팩트를 한 번 읽어 틱별 입력으로 만들고, `ReplayPlayer`가 그 위에서
임의 틱의 상태를 만든다(웹 리플레이 뷰어의 스크러빙). `verify_replay`는 같은 타임라인을
처음부터 끝까지 돌려 해시가 맞는지 본다. 첫 불일치 틱·해시를 그대로 돌려준다 —
기준을 낮추지 않는다(AGENTS §10.3).
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any

from ..core.orders import Order, parse_order
from ..core.tick import step
from ..core.units import HumanLock
from ..core.world import HASH_CONTRACT_VERSION, WorldState
from ..scenarios import load_catalog_text
from .artifacts import ArtifactStore
from .runner import MatchConfig

#: 리플레이 스크러빙용 상태 앵커 간격(틱). 600틱 = 1분 시뮬레이션.
ANCHOR_EVERY_TICKS: int = 600


@dataclass(frozen=True)
class ReplayTimeline:
    """아티팩트에서 복원한 리플레이 입력. `world`는 틱 0의 초기 상태다."""

    config: MatchConfig
    world: WorldState
    orders_by_tick: dict[int, tuple[Order, ...]]
    locks_by_tick: dict[int, tuple[HumanLock, ...]]
    hash_entries: dict[int, str]
    final_tick: int
    final_hash: str | None

    @property
    def match_id(self) -> str:
        return self.world.match_id


def load_timeline(store: ArtifactStore) -> ReplayTimeline:
    manifest = store.read_json("manifest.json")
    hashes = store.read_hashes() if store.exists("replay/hashes.json") else {}
    config = MatchConfig(
        match_id=str(manifest["match_id"]),
        scenario=str(manifest["scenario_id"]),
        seed=int(manifest["seed"]),
        time_limit_ticks=int(manifest.get("time_limit_ticks", 27_000)),
        beachhead_ticks=int(manifest.get("beachhead_ticks", 6_000)),
        record=False,
    )
    world = config.to_world()
    # 리플레이는 **그 교전이 쓴 카탈로그**로 재생한다(H-5). 원문이 아티팩트에 있으면 코드의 현재
    # 카탈로그 대신 그것을 쓴다 — 데이터가 바뀜 뒤에도 과거 교전이 자기 카탈로그로 재현된다.
    recorded_ontology = store.read_ontology_text()
    if recorded_ontology is not None:
        world = world.model_copy(update={"ontology": load_catalog_text(recorded_ontology)})

    hash_entries: dict[int, str] = {
        int(entry["tick"]): str(entry["hash"]) for entry in hashes.get("entries", [])
    }
    final: dict[str, Any] = hashes.get("final", {})
    final_tick = int(final.get("tick", world.tick)) if final else world.tick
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

    return ReplayTimeline(
        config=config,
        world=world,
        orders_by_tick={tick: tuple(orders) for tick, orders in orders_by_tick.items()},
        locks_by_tick=locks_by_tick,
        hash_entries=hash_entries,
        final_tick=final_tick,
        final_hash=final_hash,
    )


class ReplayPlayer:
    """저장된 매치의 임의 틱 상태를 만든다. 스크러빙이 잦으므로 앵커 상태를 캐시한다.

    순서는 러너와 같아야 한다: `locks[tick]`을 적용한 뒤 `step(world, orders[tick])`.
    이 순서가 틀어지면 `hashes.json`과 맞지 않는다(테스트가 고정한다).
    """

    def __init__(self, store: ArtifactStore, *, anchor_every: int = ANCHOR_EVERY_TICKS) -> None:
        if anchor_every < 1:
            raise ValueError("anchor_every must be >= 1")
        self._store = store
        self._timeline = load_timeline(store)
        self._anchor_every = anchor_every
        self._anchors: dict[int, WorldState] = {self._timeline.world.tick: self._timeline.world}
        self._cursor = self._timeline.world
        self._lock = threading.Lock()

    @property
    def store(self) -> ArtifactStore:
        return self._store

    @property
    def timeline(self) -> ReplayTimeline:
        return self._timeline

    @property
    def final_tick(self) -> int:
        return self._timeline.final_tick

    def world_at(self, tick: int) -> WorldState:
        """`tick`의 상태. 범위를 벗어나면 0 또는 마지막 틱으로 잘라 낸다."""
        target = max(0, min(int(tick), self._timeline.final_tick))
        with self._lock:
            if target == self._cursor.tick:
                return self._cursor
            # 앞으로 짧게 가는 경우(재생)는 커서에서 이어 간다.
            if 0 <= target - self._cursor.tick <= self._anchor_every:
                self._cursor = self._advance(self._cursor, target)
                return self._cursor
            anchor_tick = max((stored for stored in self._anchors if stored <= target), default=0)
            world = self._advance(self._anchors[anchor_tick], target)
            self._cursor = world
            return world

    def _advance(self, world: WorldState, target: int) -> WorldState:
        while world.tick < target:
            tick = world.tick
            locks = self._timeline.locks_by_tick.get(tick)
            if locks is not None:
                world = world.model_copy(update={"human_locks": locks})
            world = step(world, self._timeline.orders_by_tick.get(tick, ()))
            if world.tick % self._anchor_every == 0:
                self._anchors.setdefault(world.tick, world)
        return world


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
    """해시 계약 v2 검증 — **순서가 곧 진단**이다(H-4).

    ① 계약 버전 ② `ontology_hash` ③ `bake_hash` ④ 상태 해시 체인. 각 단계의 불일치는 다른
    사유 문자열로 보고한다: 데이터가 달랐는지, bake 코드(엔진 수치 해석)가 달랐는지, 엔진
    자체가 달랐는지.
    """
    manifest = store.read_json("manifest.json")
    recorded_version = manifest.get("hash_contract_version")
    if recorded_version != HASH_CONTRACT_VERSION:
        return ReplayVerification(
            ok=False,
            checked_hashes=0,
            ticks=0,
            first_mismatch_tick=None,
            expected=str(HASH_CONTRACT_VERSION),
            actual=None if recorded_version is None else str(recorded_version),
            reason="hash contract version mismatch",
        )

    timeline = load_timeline(store)
    world = timeline.world
    recorded = manifest.get("ontology_hash", manifest.get("catalog_hash"))
    if recorded is not None and str(recorded) != world.ontology_hash:
        return ReplayVerification(
            ok=False,
            checked_hashes=0,
            ticks=world.tick,
            first_mismatch_tick=world.tick,
            expected=str(recorded),
            actual=world.ontology_hash,
            reason="ontology_hash mismatch",
        )
    recorded_bake = manifest.get("ontology_bake_hash")
    if recorded_bake is not None and str(recorded_bake) != world.bake_hash:
        return ReplayVerification(
            ok=False,
            checked_hashes=0,
            ticks=world.tick,
            first_mismatch_tick=world.tick,
            expected=str(recorded_bake),
            actual=world.bake_hash,
            reason="bake mismatch",
        )
    entries = timeline.hash_entries
    final_tick = timeline.final_tick
    final_hash = timeline.final_hash
    if not entries and final_hash is None:
        return ReplayVerification(
            ok=False,
            checked_hashes=0,
            ticks=world.tick,
            first_mismatch_tick=None,
            expected=None,
            actual=None,
            reason="no recorded hashes to verify",
        )

    checked = 0
    for tick in range(final_tick):
        locks = timeline.locks_by_tick.get(tick)
        if locks is not None:
            world = world.model_copy(update={"human_locks": locks})
        world = step(world, timeline.orders_by_tick.get(tick, ()))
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

    if checked == 0:
        return ReplayVerification(
            ok=False,
            checked_hashes=0,
            ticks=world.tick,
            first_mismatch_tick=None,
            expected=None,
            actual=None,
            reason="no recorded hashes to verify",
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
