"""매치 런타임 — 클록·스케줄·라우팅·예산·아티팩트를 묶는 하네스.

여기에는 **규칙이 없다.** 검증·전달·집행은 `core`가 하고, 하네스는 순서를 정하고 기록한다.
엔진은 어댑터를 기다리지 않는다(D-5). `inline` 모드는 룰봇처럼 틱보다 빠른 어댑터를
그 틱에 그대로 돌려 결정론을 지키고, `threaded` 모드는 원격 어댑터를 스레드에 던지고
데드라인을 넘긴 결과를 버린다.
"""

from __future__ import annotations

import threading
import time
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..agents import RuleBotAdapter
from ..core.agents import AgentAdapter, AgentQuota
from ..core.ids import PROTOCOL_VERSION, TICK_MS, Side, UnitId
from ..core.orders import Order, parse_order, target_unit_id
from ..core.snapshot import FogOfWarSnapshot, Role, build_snapshot
from ..core.tick import step
from ..core.units import HumanLock
from ..core.world import WorldState
from ..scenarios import build_beachhead_scenario
from .artifacts import HASH_INTERVAL_TICKS, ArtifactStore, render_report
from .budget import SIDES, BudgetTracker, PriceCard
from .clock import MAX_SPEED, TickClock
from .router import DeliveryQueue, OrderRouter, RoutedOrder
from .scheduler import AgentScheduler, AgentSlot, Decision, SchedulerMode

SCENARIOS: dict[str, Callable[..., WorldState]] = {
    "sc-east-coast-01": build_beachhead_scenario,
}
#: SPEC §3.6 기본 cadence.
DEFAULT_CADENCES: dict[Role, int] = {"COMMANDER": 150, "BATTALION": 30, "SORTIE": 50}
#: 인간 명령 자동 만료(H-6): 30초 = 300틱.
HUMAN_ORDER_TICKS: int = 300
SCENE_LIMIT: int = 6
SCENE_KINDS = frozenset(
    {
        "LOSS",
        "COMMS_SEVERED",
        "COMMS_RESTORED",
        "MSR_INTERDICTED",
        "MSR_RESTORED",
        "PHASE_CHANGED",
        "OBJECTIVE_CHANGED",
        "HUMAN_OVERRIDE",
    }
)


class MatchStateError(RuntimeError):
    """이미 끝난 매치에 명령을 넣는 등, 상태상 허용되지 않는 요청."""


class AgentSpec(BaseModel):
    """어댑터 설정. 모델·호스트 이름만 담고 키는 절대 담지 않는다(N-13)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    adapter: Literal["rulebot", "llm"] = "rulebot"
    model: str | None = None
    base_url_env: str | None = None
    cadence_ticks: int | None = Field(default=None, ge=1)


DEFAULT_COMMANDER = AgentSpec(cadence_ticks=DEFAULT_CADENCES["COMMANDER"])
DEFAULT_BATTALION = AgentSpec(cadence_ticks=DEFAULT_CADENCES["BATTALION"])


class SideSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    commander: AgentSpec = DEFAULT_COMMANDER
    battalion: AgentSpec = DEFAULT_BATTALION
    human_override: bool = True


class BudgetSpec(BaseModel):
    """기본은 전부 무제한(None)이다. 상한은 설정으로만 켠다(D-7)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_calls_per_side: int | None = Field(default=None, ge=1)
    max_tokens_in_per_side: int | None = Field(default=None, ge=1)
    max_tokens_out_per_side: int | None = Field(default=None, ge=1)
    #: SPEC §9 표기(USD). 내부는 1/1000 USD 정수로 다룬다.
    max_cost_usd_per_side: float | None = Field(default=None, ge=0)
    price_usd_milli_per_1k_in: int = Field(default=0, ge=0)
    price_usd_milli_per_1k_out: int = Field(default=0, ge=0)

    def quotas(self) -> dict[Side, AgentQuota]:
        cost_milli = (
            None if self.max_cost_usd_per_side is None else round(self.max_cost_usd_per_side * 1000)
        )
        quota = AgentQuota(
            max_calls=self.max_calls_per_side,
            max_tokens_in=self.max_tokens_in_per_side,
            max_tokens_out=self.max_tokens_out_per_side,
            max_cost_usd_milli=cost_milli,
        )
        return {side: quota for side in SIDES}

    def price(self) -> PriceCard:
        return PriceCard(
            usd_milli_per_1k_in=self.price_usd_milli_per_1k_in,
            usd_milli_per_1k_out=self.price_usd_milli_per_1k_out,
        )


class ServerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)
    state_hz: int = Field(default=1, ge=1, le=10)
    delta_hz: int = Field(default=10, ge=1, le=20)


def _default_sides() -> dict[Side, SideSpec]:
    return {side: SideSpec() for side in SIDES}


class MatchConfig(BaseModel):
    """매치 하나의 설정 (SPEC §9 `match.toml`)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    match_id: str | None = None
    scenario: str = "sc-east-coast-01"
    seed: int = Field(default=7, ge=0)
    time_limit_ticks: int = Field(default=27_000, ge=1)
    beachhead_ticks: int = Field(default=6_000, ge=0)
    record: bool = True
    speed: float = Field(default=1.0, ge=0, le=MAX_SPEED)
    #: 틱 하나를 벽시계로 몇 ms에 돌릴지(시뮬레이션 100 ms와 별개). 테스트는 1 ms를 쓴다.
    pacing_ms: int = Field(default=TICK_MS, ge=1, le=1000)
    scheduler_mode: SchedulerMode = "inline"
    sides: dict[Side, SideSpec] = Field(default_factory=_default_sides)
    budget: BudgetSpec = Field(default_factory=BudgetSpec)
    server: ServerSpec = Field(default_factory=ServerSpec)

    @classmethod
    def from_toml(cls, path: Path) -> MatchConfig:
        data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_mapping(data)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> MatchConfig:
        match: Mapping[str, Any] = data.get("match", {})
        side_data: Mapping[str, Any] = data.get("side", {})
        sides = {side: SideSpec.model_validate(side_data.get(side.lower(), {})) for side in SIDES}
        return cls(
            match_id=match.get("match_id"),
            scenario=match.get("scenario", "sc-east-coast-01"),
            seed=match.get("seed", 7),
            time_limit_ticks=match.get("time_limit_ticks", 27_000),
            beachhead_ticks=match.get("beachhead_ticks", 6_000),
            record=match.get("record", True),
            speed=match.get("speed", 1.0),
            pacing_ms=match.get("pacing_ms", TICK_MS),
            scheduler_mode=match.get("scheduler_mode", "inline"),
            sides=sides,
            budget=BudgetSpec.model_validate(data.get("budget", {})),
            server=ServerSpec.model_validate(data.get("server", {})),
        )

    def resolved_match_id(self, fallback: str | None = None) -> str:
        if fallback is not None:
            return fallback
        if self.match_id is not None:
            return self.match_id
        return default_match_id(self.scenario, self.seed)

    def to_world(self, match_id: str | None = None) -> WorldState:
        factory = SCENARIOS.get(self.scenario)
        if factory is None:
            raise ValueError(f"unknown scenario: {self.scenario!r}")
        world = factory(seed=self.seed)
        return world.model_copy(
            update={
                "match_id": self.resolved_match_id(match_id),
                "time_limit_ticks": self.time_limit_ticks,
                "beachhead_ticks": self.beachhead_ticks,
            }
        )


def default_match_id(scenario: str, seed: int) -> str:
    return f"m-s{seed}-{scenario.removeprefix('sc-')}"


def build_agent(side: Side, spec: AgentSpec, *, role: Role) -> AgentAdapter:
    """설정 → 어댑터. Phase 1은 룰봇만 있다(LLM은 Phase 2, D-4)."""
    if spec.adapter == "rulebot":
        return RuleBotAdapter(side, agent_id=f"rulebot-{side.lower()}-{role.lower()}")
    raise ValueError("adapter 'llm' is Phase 2 (D-4); set adapter = 'rulebot' for a Phase 1 match")


@dataclass(frozen=True)
class MatchResult:
    match_id: str
    scenario_id: str
    seed: int
    ticks: int
    phase: str
    winner: Side | None
    score: dict[str, int]
    alive: dict[str, int]
    state_hash: str
    end_reason: str
    stopped: bool
    duration_wall_seconds: float
    artifacts: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "match_id": self.match_id,
            "scenario_id": self.scenario_id,
            "seed": self.seed,
            "protocol_version": PROTOCOL_VERSION,
            "ticks": self.ticks,
            "phase": self.phase,
            "winner": self.winner,
            "score": self.score,
            "alive": self.alive,
            "state_hash": self.state_hash,
            "end_reason": self.end_reason,
            "stopped": self.stopped,
            "duration_wall_seconds": self.duration_wall_seconds,
            "artifacts": self.artifacts,
        }


class MatchRunner:
    """매치 하나를 틱 단위로 전진시키고, 끝나면 아티팩트를 남긴다."""

    def __init__(
        self,
        config: MatchConfig,
        *,
        world: WorldState | None = None,
        artifacts_root: Path | None = None,
        clock: TickClock | None = None,
        router: OrderRouter | None = None,
        tracker: BudgetTracker | None = None,
        artifacts: ArtifactStore | None = None,
    ) -> None:
        self.config = config
        self.world = world if world is not None else config.to_world()
        self.clock = clock or TickClock(tick_ms=config.pacing_ms, speed=config.speed)
        self.router = router or OrderRouter()
        self.tracker = tracker or BudgetTracker(config.budget.quotas(), price=config.budget.price())
        self._scheduler = AgentScheduler(
            self._build_slots(), mode=config.scheduler_mode, tracker=self.tracker
        )
        self._artifacts: ArtifactStore | None = None
        if config.record:
            self._artifacts = artifacts or ArtifactStore(
                artifacts_root or Path("runs"), self.world.match_id
            )
            self._artifacts.create()
            self._artifacts.write_manifest(self._manifest())

        self._human = DeliveryQueue()
        self._lock = threading.RLock()
        self._paused = threading.Event()
        self._stop = threading.Event()
        self._started_wall = time.monotonic()
        self._finished = False
        self._stopped = False
        self._last_result: MatchResult | None = None

        self._accepted = 0
        self._by_reason: dict[str, int] = {}
        self._decisions: dict[str, int] = {}
        self._human_orders = 0
        self._overrides = 0
        self._comms_events = 0
        self._hash_entries: list[tuple[int, str]] = []
        self._scenes: list[dict[str, Any]] = []

    # ---------- 실행 ----------

    @property
    def finished(self) -> bool:
        return self._finished

    @property
    def stopped(self) -> bool:
        return self._stopped

    @property
    def paused(self) -> bool:
        return self._paused.is_set()

    @property
    def artifacts(self) -> ArtifactStore | None:
        return self._artifacts

    @property
    def lock(self) -> threading.RLock:
        """서버 스레드가 세계를 읽을 때 잡는 잠금."""
        return self._lock

    def pause(self) -> None:
        self._paused.set()

    def resume(self) -> None:
        self._paused.clear()

    def set_speed(self, speed: float) -> None:
        self.clock.set_speed(speed)

    def request_stop(self) -> None:
        self._stop.set()

    def advance(self) -> None:
        """한 틱 전진. 클록은 여기서 기다리지 않는다."""
        with self._lock:
            if self._finished or self.world.phase == "ENDED":
                return
            world = self.world
            tick = world.tick
            decisions: tuple[Decision, ...] = (
                *self._scheduler.collect(tick),
                *self._scheduler.trigger(world),
            )
            for decision in decisions:
                self._decisions[decision.status] = self._decisions.get(decision.status, 0) + 1
            result = self.router.route(
                world, decisions=decisions, human_orders=self._human.drain(tick)
            )
            if result.locks != world.human_locks:
                world = world.model_copy(update={"human_locks": result.locks})
                self._log_locks(tick, result.locks)
                self.world = world
            for routed in result.routed:
                self._account(routed)
                self._log_order(tick, routed)
            world = step(world, result.accepted)
            self.world = world
            self._record_events(tick)
            if world.tick % HASH_INTERVAL_TICKS == 0:
                self._hash_entries.append((world.tick, world.state_hash()))
            if world.phase == "ENDED":
                self.finish()

    def run(self, *, max_ticks: int | None = None) -> MatchResult:
        """클록에 맞춰 끝까지(또는 `max_ticks`까지) 돈다. 일시정지·종료를 존중한다."""
        self.clock.start()
        while True:
            if self._stop.is_set():
                self._stopped = True
                break
            if self._finished or self.world.phase == "ENDED":
                break
            if max_ticks is not None and self.world.tick >= max_ticks:
                break
            if self._paused.is_set():
                time.sleep(0.01)
                continue
            self.advance()
            if self.clock.interval_s() > 0:
                self.clock.wait_next()
        return self.finish()

    def finish(self) -> MatchResult:
        """결과·지표·리포트를 확정한다. 여러 번 불러도 한 번만 쓴다."""
        with self._lock:
            if self._last_result is not None:
                return self._last_result
            world = self.world
            alive = {
                "BLUE": sum(1 for u in world.units if u.side == "BLUE" and u.alive),
                "RED": sum(1 for u in world.units if u.side == "RED" and u.alive),
            }
            stopped = self._stopped or self._stop.is_set()
            result = MatchResult(
                match_id=world.match_id,
                scenario_id=world.scenario_id,
                seed=world.seed,
                ticks=world.tick,
                phase=world.phase,
                winner=world.winner,
                score={"BLUE": world.score("BLUE"), "RED": world.score("RED")},
                alive=alive,
                state_hash=world.state_hash(),
                end_reason=self._end_reason(alive, stopped=stopped),
                stopped=stopped,
                duration_wall_seconds=round(time.monotonic() - self._started_wall, 3),
                artifacts=str(self._artifacts.root) if self._artifacts is not None else None,
            )
            self._finished = True
            if self._artifacts is not None:
                metrics = self.metrics()
                self._artifacts.write_hashes(
                    self._hash_entries,
                    final_tick=world.tick,
                    final_hash=result.state_hash,
                )
                self._artifacts.write_result(result.as_dict())
                self._artifacts.write_metrics(metrics)
                self._artifacts.write_report(
                    render_report(
                        manifest=self._manifest(),
                        result=result.as_dict(),
                        metrics=metrics,
                        scenes=self._scenes,
                    )
                )
            self._scheduler.close()
            self._last_result = result
            return result

    # ---------- 입력(인간 지휘관) ----------

    def submit_human_order(self, *, side: Side, payload: Mapping[str, Any]) -> dict[str, Any]:
        """인간 명령 접수(H-1~H-6). 접수 판정을 즉시 돌려주고, 실제 집행은 엔진이 다시 판정한다."""
        with self._lock:
            world = self.world
            if world.phase == "ENDED" or self._finished:
                raise MatchStateError("match already ended")
            tick = world.tick
            prepared = prepare_human_order(
                world, side=side, payload=payload, sequence=self._human_orders
            )
            verdict = self.router.validate_one(world, prepared)
            self._human_orders += 1
            if not verdict.accepted:
                self._by_reason[verdict.reason] = self._by_reason.get(verdict.reason, 0) + 1
                self._log_order(
                    tick,
                    RoutedOrder(order=prepared, verdict=verdict, source="human"),
                )
                return {
                    "status": verdict.status,
                    "reason": verdict.reason,
                    "detail": verdict.detail,
                    "order_id": prepared.order_id,
                    "tick": tick,
                }
            unit_id = target_unit_id(prepared)
            if unit_id is not None:
                locks = self.router.claim(world, side=side, unit_id=unit_id)
                world = world.model_copy(update={"human_locks": locks})
                self._log_locks(tick, locks)
                self.world = world
            due_tick = tick + max(1, verdict.deliver_ticks)
            self._human.push(prepared, due_tick=due_tick)
            return {
                "status": verdict.status,
                "reason": verdict.reason,
                "detail": verdict.detail,
                "order_id": prepared.order_id,
                "tick": tick,
                "due_tick": due_tick,
                "deliver_ticks": verdict.deliver_ticks,
            }

    def claim_override(self, *, side: Side, unit_id: UnitId) -> dict[str, Any]:
        with self._lock:
            if self._finished or self.world.phase == "ENDED":
                raise MatchStateError("match already ended")
            locks = self.router.claim(self.world, side=side, unit_id=unit_id)
            self.world = self.world.model_copy(update={"human_locks": locks})
            self._log_locks(self.world.tick, locks)
            self._overrides += 1
            lock = next(lock for lock in locks if lock.unit_id == unit_id)
            return {
                "unit_id": unit_id,
                "tick": self.world.tick,
                "since_tick": lock.since_tick,
                "until_tick": lock.until_tick,
            }

    def release_override(self, *, unit_id: UnitId) -> dict[str, Any]:
        with self._lock:
            locks = self.router.release(self.world, unit_id=unit_id)
            self.world = self.world.model_copy(update={"human_locks": locks})
            self._log_locks(self.world.tick, locks)
            return {"unit_id": unit_id, "tick": self.world.tick, "released": True}

    def snapshot(
        self,
        side: Side,
        role: Role,
        *,
        formation_id: str | None = None,
    ) -> FogOfWarSnapshot:
        with self._lock:
            return build_snapshot(self.world, side, role, formation_id=formation_id)

    # ---------- 지표 ----------

    def metrics(self) -> dict[str, Any]:
        with self._lock:
            world = self.world
            rejected = sum(self._by_reason.values())
            issued = self._accepted + rejected + len(self._human)
            uptime: dict[str, float] = {}
            for side in SIDES:
                route = world.route_of(side)
                elapsed = max(1, world.tick)
                uptime[side] = (
                    0.0 if route is None else round(min(1.0, route.uptime_ticks / elapsed), 4)
                )
            return {
                "match_id": world.match_id,
                "scenario_id": world.scenario_id,
                "seed": world.seed,
                "protocol_version": PROTOCOL_VERSION,
                "evidence_layer": "T0",
                "ticks": world.tick,
                "order_validity": round(self._accepted / issued, 4) if issued else 1.0,
                "orders": {
                    "accepted": self._accepted,
                    "rejected": rejected,
                    "pending_delivery": len(self._human),
                    "by_reason": dict(sorted(self._by_reason.items())),
                },
                "msr_uptime": uptime,
                "comms_severing_events": self._comms_events,
                "human": {"orders": self._human_orders, "overrides": self._overrides},
                "decisions": dict(sorted(self._decisions.items())),
                "budget": [usage.model_dump(mode="json") for usage in self.tracker.snapshot()],
                "duration_wall_seconds": round(time.monotonic() - self._started_wall, 3),
            }

    # ---------- 내부 ----------

    def _build_slots(self) -> tuple[AgentSlot, ...]:
        slots: list[AgentSlot] = []
        for side in SIDES:
            spec = self.config.sides[side]
            commander = build_agent(side, spec.commander, role="COMMANDER")
            battalion = build_agent(side, spec.battalion, role="BATTALION")
            slots.append(
                AgentSlot.for_agent(
                    commander,
                    side,
                    "COMMANDER",
                    cadence_ticks=spec.commander.cadence_ticks or DEFAULT_CADENCES["COMMANDER"],
                )
            )
            slots.append(
                AgentSlot.for_agent(
                    battalion,
                    side,
                    "BATTALION",
                    cadence_ticks=spec.battalion.cadence_ticks or DEFAULT_CADENCES["BATTALION"],
                    formation_id=self._formation_of(side),
                )
            )
            slots.append(
                AgentSlot.for_agent(
                    commander, side, "SORTIE", cadence_ticks=DEFAULT_CADENCES["SORTIE"]
                )
            )
        return tuple(slots)

    def _formation_of(self, side: Side) -> str | None:
        for formation in self.world.formations:
            if formation.side == side:
                return formation.formation_id
        return None

    def _manifest(self) -> dict[str, Any]:
        world = self.world
        return {
            "match_id": world.match_id,
            "scenario_id": world.scenario_id,
            "seed": world.seed,
            "protocol_version": PROTOCOL_VERSION,
            "time_limit_ticks": world.time_limit_ticks,
            "beachhead_ticks": world.beachhead_ticks,
            "record": self.config.record,
            "speed": self.config.speed,
            "pacing_ticks_ms": self.config.pacing_ms,
            "scheduler_mode": self.config.scheduler_mode,
            "created_at": datetime.now(UTC).isoformat(timespec="seconds"),
            "static_context_id": world.static_context_id(),
            "initial_state_hash": world.state_hash(),
            "agents": [
                {
                    "side": slot.side,
                    "role": slot.role,
                    "agent_id": slot.agent_id,
                    "kind": slot.agent.describe().kind,
                    "model": slot.agent.describe().model,
                    "endpoint_host": slot.agent.describe().endpoint_host,
                    "cadence_ticks": slot.cadence_ticks,
                    "deadline_ticks": slot.deadline_ticks,
                }
                for slot in self._scheduler.slots
            ],
            "human_override": {side: self.config.sides[side].human_override for side in SIDES},
            "budget": self.config.budget.model_dump(mode="json"),
        }

    def _account(self, routed: RoutedOrder) -> None:
        if routed.verdict.accepted:
            self._accepted += 1
            return
        reason = routed.verdict.reason
        self._by_reason[reason] = self._by_reason.get(reason, 0) + 1

    def _log_order(self, tick: int, routed: RoutedOrder) -> None:
        if self._artifacts is None:
            return
        self._artifacts.append_order(
            {
                "tick": tick,
                "status": routed.verdict.status,
                "reason": routed.verdict.reason,
                "detail": routed.verdict.detail,
                "source": routed.source,
                "reidentified": routed.reidentified,
                "order": routed.order.model_dump(mode="json"),
            }
        )

    def _log_locks(self, tick: int, locks: tuple[HumanLock, ...]) -> None:
        if self._artifacts is None:
            return
        self._artifacts.append_lock(
            {
                "tick": tick,
                "locks": [lock.model_dump(mode="json") for lock in locks],
            }
        )

    def _record_events(self, tick: int) -> None:
        events = [event for event in self.world.events if event.tick == tick]
        if not events:
            return
        for event in events:
            if event.kind == "COMMS_SEVERED":
                self._comms_events += 1
            if event.kind in SCENE_KINDS and len(self._scenes) < SCENE_LIMIT:
                self._scenes.append(
                    {"tick": event.tick, "kind": event.kind, "summary": event.summary}
                )
            if self._artifacts is not None:
                self._artifacts.append_event(event.model_dump(mode="json"))

    def _end_reason(self, alive: Mapping[str, int], *, stopped: bool) -> str:
        world = self.world
        if stopped:
            return "stopped"
        if world.phase != "ENDED":
            return "tick limit"
        if alive["BLUE"] == 0 and alive["RED"] == 0:
            return "mutual annihilation"
        if alive["RED"] == 0:
            return "annihilation"
        if alive["BLUE"] == 0:
            return "annihilation"
        ending = next(
            (e for e in reversed(world.events) if e.kind == "OBJECTIVE_CHANGED"),
            None,
        )
        if ending is not None and "(" in ending.summary and ending.summary.endswith(")"):
            return ending.summary.rsplit("(", 1)[-1].rstrip(")")
        return "score"


def prepare_human_order(
    world: WorldState,
    *,
    side: Side,
    payload: Mapping[str, Any],
    sequence: int = 0,
    expires_ticks: int = HUMAN_ORDER_TICKS,
) -> Order:
    """클라이언트 JSON에 인간 명령 봉투를 채운다(issuer=HUMAN, priority=0, 30초 만료)."""
    data: dict[str, Any] = dict(payload)
    declared = data.get("side", side)
    if declared != side:
        raise ValueError(f"order side {declared!r} does not match request side {side!r}")
    tick = world.tick
    data["side"] = side
    data["issuer"] = "HUMAN"
    data["priority"] = 0
    data["issued_at_tick"] = tick
    data.setdefault("expires_at_tick", tick + expires_ticks)
    data.setdefault("order_id", f"ord-{tick:06d}-{900 + sequence % 100:03d}")
    return parse_order(data)
