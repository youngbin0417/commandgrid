"""FastAPI 앱 — 매치 수명주기·REST API·WebSocket (SPEC §3.1, §7.3).

서버는 시뮬레이션을 계산하지 않는다. 매치 스레드가 하네스를 돌리고, 서버는 그 상태를
발행(publish)하며 인간 명령을 접수한다. 관전자는 읽기만 한다.

| 엔드포인트 | 메서드 | 용도 |
|---|---|---|
| `/healthz` | GET | 상태 |
| `/matches` | POST·GET | 매치 생성(자동 시작 옵션) · 목록 |
| `/matches/{id}` | GET | 요약 |
| `/matches/{id}/start` | POST | 시작/재개 |
| `/matches/{id}/pause` | POST | 일시정지 |
| `/matches/{id}/speed` | POST | 배속(0 = 가속, 0.5~8) |
| `/matches/{id}/stop` | POST | 종료 |
| `/matches/{id}/orders` | POST | 인간 명령 접수 |
| `/matches/{id}/override` | POST | 부대 잡기/놓기 |
| `/matches/{id}/coa` | GET | 최신 COA·승인 큐(설계 §4.8, P4-6) |
| `/matches/{id}/approval` | POST | 보류 항 승인·기각·수정 |
| `/matches/{id}/decisions` | GET | 결정 감사 추적(라우팅+신용, 설계 §4.8 ⑤) |
| `/matches/{id}/snapshot` | GET | 지휘관 관측(Fog of War) |
| `/matches/{id}/state` | GET | 관전자 상태(최신 틱) |
| `/matches/{id}/map` | GET | 정적 지도(지형·목표·보급로·공역) |
| `/matches/{id}/metrics` | GET | 지표 |
| `/matches/{id}/replay` | GET | 리플레이 매니페스트(검증 옵션) |
| `/matches/{id}/artifacts[/{name}]` | GET | 아티팩트 목록·파일 |
| `/matches/{id}/stream` (별칭 `/ws`) | WS | 상태·델타·이벤트 |
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..core.ids import PROTOCOL_VERSION, Side
from ..core.snapshot import Role
from ..core.world import WorldState
from ..harness.clock import MAX_SPEED
from ..harness.runner import (
    SCENARIOS,
    MatchConfig,
    MatchConfigError,
    MatchRunner,
    MatchStateError,
    api_key_env_names,
    apply_agent_selectors,
    base_url_env_names,
    model_env_names,
)
from ..harness.seat import SEAT_MODES
from . import console_api, human_api, map_api, moe_api, replay_api, static, ws

MatchStatus = Literal["created", "running", "paused", "finished", "stopped"]
POLL_SECONDS: float = 0.02
WS_NOT_FOUND: int = 4404


class MatchRequest(MatchConfig):
    """`POST /matches` 본문 — `MatchConfig` + 자동 시작 여부 + 어댑터 선택자.

    `blue_agent`/`red_agent`는 편의 필드다. `[side.blue]`처럼 상세 설정을 직접 넣어도 된다.
    """

    auto_start: bool = True
    blue_agent: str | None = None
    red_agent: str | None = None


class SpeedRequest(BaseModel):
    """`POST /matches/{id}/speed` 본문. 0은 가속(가능한 한 빨리)."""

    model_config = ConfigDict(extra="forbid")

    speed: float = Field(ge=0, le=MAX_SPEED)


class StopRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str | None = Field(default=None, max_length=120)


class MatchRuntime:
    """매치 하나의 실행 스레드와 수명주기. 세계는 불변이므로 참조만 읽는다."""

    def __init__(self, config: MatchConfig, *, runs_root: Path) -> None:
        self.config = config
        self.match_id = config.resolved_match_id()
        self.runner = MatchRunner(config, artifacts_root=runs_root)
        #: 콘솔 ⑥의 표본(틱 훅) — 세계를 바꾸지 않고 세기만 한다(P4-9).
        self.moe = moe_api.MoeTracker()
        self.moe.prime(self.runner.world)
        self.created_at = time.time()
        self._thread: threading.Thread | None = None
        self._status: MatchStatus = "created"

    @property
    def status(self) -> MatchStatus:
        return self._status

    @property
    def finished(self) -> bool:
        return self._status in ("finished", "stopped")

    @property
    def thread(self) -> threading.Thread | None:
        return self._thread

    @property
    def world(self) -> WorldState:
        return self.runner.world

    def start(self) -> dict[str, Any]:
        if self.finished:
            return self.summary()
        if self._thread is not None:
            self.runner.resume()
            self._status = "running"
            return self.summary()
        self.runner.resume()
        self._thread = threading.Thread(target=self._loop, name=f"cg-{self.match_id}", daemon=True)
        self._status = "running"
        self._thread.start()
        return self.summary()

    def pause(self) -> dict[str, Any]:
        if self._status == "running":
            self.runner.pause()
            self._status = "paused"
        return self.summary()

    def set_speed(self, speed: float) -> dict[str, Any]:
        if self.finished:
            raise MatchStateError("match already ended")
        self.runner.set_speed(speed)
        return self.summary()

    def stop(self) -> dict[str, Any]:
        self.runner.request_stop()
        if self._thread is None:
            self._status = "stopped"
            self.runner.finish()
            return self.summary()
        self._thread.join(timeout=2.0)
        return self.summary()

    def summary(self) -> dict[str, Any]:
        with self.runner.lock:
            world = self.runner.world
            artifacts = self.runner.artifacts
            return {
                "match_id": self.match_id,
                "status": self._status,
                "scenario_id": world.scenario_id,
                "seed": world.seed,
                "tick": world.tick,
                "phase": world.phase,
                "winner": world.winner,
                "score": {"BLUE": world.score("BLUE"), "RED": world.score("RED")},
                "alive": {
                    "BLUE": sum(1 for u in world.units if u.side == "BLUE" and u.alive),
                    "RED": sum(1 for u in world.units if u.side == "RED" and u.alive),
                },
                "speed": self.runner.clock.speed,
                "paused": self.runner.paused,
                "record": self.config.record,
                "state_hash": world.state_hash(),
                "artifacts": None if artifacts is None else str(artifacts.root),
            }

    def _loop(self) -> None:
        try:
            self.runner.run(on_tick=self.moe.sample)
        finally:
            self._status = "stopped" if self.runner.stopped else "finished"

    def step(self) -> None:
        """한 틱 전진 + MOE 표본. `MatchRunner.advance()`와 달리 ⑥의 표본이 쌓인다."""
        self.runner.advance()
        self.moe.sample(self.runner)

    def console_blocks(self, *, side: Side, view: ws.View) -> dict[str, Any]:
        """`state` 메시지에 붙는 콘솔 블록 — 뷰 격리는 `console_api`가 한다(I-6)."""
        return console_api.console_state(self.runner, self.moe, side=side, view=view)


class MatchRegistry:
    """프로세스가 소유한 매치들. 한 매치 = 한 스레드 = 한 아티팩트 디렉터리."""

    def __init__(self, *, runs_root: Path) -> None:
        self._runs_root = Path(runs_root)
        self._matches: dict[str, MatchRuntime] = {}
        self._lock = threading.Lock()

    @property
    def runs_root(self) -> Path:
        return self._runs_root

    def create(self, request: MatchConfig) -> MatchRuntime:
        match_id = request.match_id or f"m-{uuid.uuid4().hex[:10]}"
        config = request.model_copy(update={"match_id": match_id})
        runtime = MatchRuntime(config, runs_root=self._runs_root)
        with self._lock:
            if match_id in self._matches:
                raise ValueError(f"match already exists: {match_id}")
            self._matches[match_id] = runtime
        return runtime

    def get(self, match_id: str) -> MatchRuntime:
        with self._lock:
            runtime = self._matches.get(match_id)
        if runtime is None:
            raise KeyError(match_id)
        return runtime

    def all(self) -> tuple[MatchRuntime, ...]:
        with self._lock:
            return tuple(self._matches.values())

    def shutdown(self) -> None:
        for runtime in self.all():
            runtime.runner.request_stop()
        for runtime in self.all():
            thread = runtime.thread
            if thread is not None:
                thread.join(timeout=2.0)


def _runtime(registry: MatchRegistry, match_id: str) -> MatchRuntime:
    try:
        return registry.get(match_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=f"unknown match: {match_id}") from exc


def create_app(
    *,
    runs_root: Path | str | None = None,
    web_dist: Path | str | None = None,
) -> FastAPI:
    """앱 팩토리. `runs_root`는 매치 아티팩트 루트(기본 `runs/`), `web_dist`는 빌드된 웹 UI."""
    registry = MatchRegistry(runs_root=Path(runs_root) if runs_root is not None else Path("runs"))
    served_web = static.web_dist_path(web_dist) is not None

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            registry.shutdown()

    app = FastAPI(
        title="CommandGrid",
        version=f"0.1.0-protocol{PROTOCOL_VERSION}",
        lifespan=lifespan,
    )
    app.state.registry = registry

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "protocol_version": PROTOCOL_VERSION,
            "matches": len(registry.all()),
            "web_ui": served_web,
            "mode": "live",
        }

    @app.get("/config")
    def get_config() -> dict[str, Any]:
        """웹 UI가 `POST /matches` 본문을 만들 때 쓰는 기본값(시나리오·시드·길이)."""
        defaults = MatchConfig()
        return {
            "scenarios": sorted(SCENARIOS),
            "defaults": {
                "scenario": defaults.scenario,
                "seed": defaults.seed,
                "time_limit_ticks": defaults.time_limit_ticks,
                "beachhead_ticks": defaults.beachhead_ticks,
                "speed": defaults.speed,
                "pacing_ms": defaults.pacing_ms,
                "record": defaults.record,
                "seat_mode": defaults.seat_mode,
                "auto_start": True,
            },
            "seat_modes": list(SEAT_MODES),
            "speed_range": {"min": 0.0, "max": MAX_SPEED, "accelerated": 0.0},
            "agents": {
                "adapters": ["rulebot", "llm"],
                #: 선택자는 제공자 이름이 아니라 `llm[:MODEL][@BASE_URL]` 하나다(D-4).
                "selectors": ["rulebot", "llm", "llm:MODEL", "llm:MODEL@BASE_URL"],
                #: 어떤 환경변수 **이름**을 채우면 되는지. 값·키는 절대 내보내지 않는다(N-13).
                "env_names": {
                    "base_url": list(base_url_env_names("BLUE")),
                    "api_key": list(api_key_env_names("BLUE")),
                    "model": list(model_env_names("BLUE")),
                },
                #: "환경변수가 채워졌는지"만. 값은 아니다.
                "ready": {
                    side: bool(
                        any(os.environ.get(name) for name in base_url_env_names(side))
                        and any(os.environ.get(name) for name in model_env_names(side))
                    )
                    for side in ("BLUE", "RED")
                },
            },
            "web_ui": served_web,
        }

    @app.post("/matches", status_code=201)
    def create_match(request: MatchRequest) -> dict[str, Any]:
        try:
            config = apply_agent_selectors(request, blue=request.blue_agent, red=request.red_agent)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            runtime = registry.create(config)
        except MatchConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if request.auto_start:
            runtime.start()
        return {**runtime.summary(), "ws_url": f"/matches/{runtime.match_id}/stream"}

    @app.get("/matches")
    def list_matches() -> dict[str, Any]:
        return {"matches": [runtime.summary() for runtime in registry.all()]}

    @app.get("/matches/{match_id}")
    def get_match(match_id: str) -> dict[str, Any]:
        return _runtime(registry, match_id).summary()

    @app.post("/matches/{match_id}/start")
    def start_match(match_id: str) -> dict[str, Any]:
        return _runtime(registry, match_id).start()

    @app.post("/matches/{match_id}/pause")
    def pause_match(match_id: str) -> dict[str, Any]:
        return _runtime(registry, match_id).pause()

    @app.post("/matches/{match_id}/speed")
    def set_speed(match_id: str, request: SpeedRequest) -> dict[str, Any]:
        runtime = _runtime(registry, match_id)
        try:
            return runtime.set_speed(request.speed)
        except (MatchStateError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/matches/{match_id}/stop")
    def stop_match(match_id: str, request: StopRequest | None = None) -> dict[str, Any]:
        del request  # 종료 사유는 지금 기록하지 않는다(아티팩트 result.json의 stopped 사용)
        return _runtime(registry, match_id).stop()

    @app.post("/matches/{match_id}/orders")
    def submit_order(match_id: str, request: human_api.HumanOrderRequest) -> dict[str, Any]:
        runtime = _runtime(registry, match_id)
        try:
            return human_api.submit_order(runtime.runner, request)
        except MatchStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (ValidationError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/matches/{match_id}/override")
    def override(match_id: str, request: human_api.OverrideRequest) -> dict[str, Any]:
        runtime = _runtime(registry, match_id)
        try:
            return human_api.apply_override(runtime.runner, request)
        except MatchStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/matches/{match_id}/coa")
    def get_coa(match_id: str, side: Side | None = None) -> dict[str, Any]:
        """최신 COA와 승인 큐 — 보류 항·만료 시각·트리거 사유(설계 §4.8 ②·③)."""
        return human_api.coa_state(_runtime(registry, match_id).runner, side=side)

    @app.get("/matches/{match_id}/decisions")
    def get_decisions(match_id: str, side: Side | None = None, limit: int = 40) -> dict[str, Any]:
        """결정 감사 추적 — 라우팅 행에 신용을 조인한다(설계 §4.8 ⑤, P4-9).

        `side`를 주면 그 진영만 본다 — `fog` 콘솔의 호출 방식이다(I-6).
        """
        return console_api.decision_rows(
            _runtime(registry, match_id).runner, side=side, limit=limit
        )

    @app.post("/matches/{match_id}/approval")
    def post_approval(match_id: str, request: human_api.ApprovalRequest) -> dict[str, Any]:
        """보류 항 승인·기각·수정(§4.5). 승인된 항은 다음 틱의 명령 대기열로 들어간다."""
        runtime = _runtime(registry, match_id)
        try:
            return human_api.resolve_approval(runtime.runner, request)
        except MatchStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/matches/{match_id}/snapshot")
    def get_snapshot(
        match_id: str,
        side: Side = "BLUE",
        role: Role = "BATTALION",
        formation_id: str | None = None,
    ) -> dict[str, Any]:
        runtime = _runtime(registry, match_id)
        snapshot = runtime.runner.snapshot(side, role, formation_id=formation_id)
        return snapshot.model_dump(mode="json")

    @app.get("/matches/{match_id}/state")
    def get_state(
        match_id: str,
        side: Side = "BLUE",
        view: ws.View = "spectator",
    ) -> dict[str, Any]:
        runtime = _runtime(registry, match_id)
        return ws.state_message(
            runtime.world,
            side=side,
            view=view,
            console=runtime.console_blocks(side=side, view=view),
        )

    @app.get("/matches/{match_id}/map")
    def get_map(match_id: str) -> dict[str, Any]:
        """정적 지도 — 지형·목표·보급로 형상·공역(틱이 바뀌어도 같다)."""
        runtime = _runtime(registry, match_id)
        return map_api.map_payload(runtime.world)

    @app.get("/matches/{match_id}/metrics")
    def get_metrics(match_id: str) -> dict[str, Any]:
        return _runtime(registry, match_id).runner.metrics()

    @app.get("/matches/{match_id}/replay")
    def get_replay(match_id: str, verify: bool = False) -> dict[str, Any]:
        runtime = _runtime(registry, match_id)
        try:
            return replay_api.replay_summary(runtime.runner.artifacts, verify=verify)
        except replay_api.ArtifactsUnavailable as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/matches/{match_id}/artifacts")
    def list_artifacts(match_id: str) -> dict[str, Any]:
        runtime = _runtime(registry, match_id)
        try:
            return replay_api.artifacts_listing(runtime.runner.artifacts)
        except replay_api.ArtifactsUnavailable as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/matches/{match_id}/artifacts/{name:path}")
    def read_artifact(match_id: str, name: str) -> FileResponse:
        runtime = _runtime(registry, match_id)
        try:
            path = replay_api.artifact_file(runtime.runner.artifacts, name)
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(status_code=404, detail=f"unknown artifact: {name}") from exc
        except replay_api.ArtifactsUnavailable as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return FileResponse(path)

    @app.websocket("/matches/{match_id}/stream")
    @app.websocket("/matches/{match_id}/ws")
    async def stream(
        websocket: WebSocket,
        match_id: str,
        side: Side = "BLUE",
        view: ws.View = "spectator",
    ) -> None:
        try:
            runtime = registry.get(match_id)
        except KeyError:
            await websocket.close(code=WS_NOT_FOUND)
            return
        await websocket.accept()
        session = ws.StreamSession(
            side=side,
            view=view,
            console=lambda world: runtime.console_blocks(side=side, view=view),
        )
        try:
            while True:
                messages = session.pull(runtime.world)
                for message in messages:
                    await websocket.send_json(message)
                if runtime.finished:
                    await websocket.send_json(session.final(runtime.world))
                    break
                await asyncio.sleep(POLL_SECONDS)
        except WebSocketDisconnect:
            return
        await websocket.close()

    static.mount_web(app, dist=web_dist)
    return app


app = create_app()
