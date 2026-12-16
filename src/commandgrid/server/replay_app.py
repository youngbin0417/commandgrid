"""리플레이 웹 서버 — `cg replay serve runs/{id}` (SPEC §7.4, §9).

저장된 매치(`runs/{id}/`)를 웹 UI에 그대로 물린다. 상태는 `harness.replay.ReplayPlayer`가
명령·잠금 로그로 재현하고, 전송 형식은 라이브 매치와 같다(`server/ws.py`). 그래서 웹
클라이언트는 같은 코드로 관전·리플레이를 모두 그린다.

| 엔드포인트 | 메서드 | 용도 |
|---|---|---|
| `/healthz` | GET | 상태 |
| `/replay` | GET | 매니페스트·해시·건수·지표(`?verify=true`면 해시 체인 검증) |
| `/replay/map` | GET | 정적 지도(지형·목표·보급로·공역) |
| `/replay/state` | GET | `tick`·`side`·`view`의 상태(스크러빙) |
| `/replay/events` | GET | 구간 이벤트(`from_tick`·`to_tick`) |
| `/replay/orders` | GET | 구간 명령 로그(AI 의사결정·판정·rationale) |
| `/replay/stream` | WS | `from_tick`부터 `speed`배속으로 재생 |

재생은 클라이언트가 스크러빙할 때 연결을 끊고 새 `from_tick`으로 다시 여는 방식이다.
서버는 상태를 읽기만 한다 — 판정·집행은 저장된 로그가 이미 갖고 있다.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect

from ..core.ids import PROTOCOL_VERSION, Side
from ..core.snapshot import Role, build_snapshot
from ..harness.artifacts import ArtifactStore
from ..harness.replay import ReplayPlayer
from ..harness.seat import c2_seat
from . import console_api, map_api, replay_api, static, ws

#: 재생 배속 허용 범위. 라이브 매치는 8배속까지이고, 리플레이는 느린 쪽도 허용한다.
MIN_REPLAY_SPEED: float = 0.25
MAX_REPLAY_SPEED: float = 8.0
#: 이벤트·명령 로그 한 번에 돌려주는 최대 행 수.
LOG_LIMIT: int = 400


def _player(store: ArtifactStore) -> ReplayPlayer:
    try:
        return ReplayPlayer(store)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=f"not a replay: {exc}") from exc


def _metrics(store: ArtifactStore) -> dict[str, Any]:
    if not store.exists("metrics.json"):
        return {}
    return store.read_json("metrics.json")


def replay_meta(player: ReplayPlayer, *, verify: bool = False) -> dict[str, Any]:
    """매니페스트·해시·건수 + 재생에 필요한 범위. `verify=true`면 해시 체인을 대조한다."""
    store = player.store
    try:
        summary = replay_api.replay_summary(store, verify=verify)
    except replay_api.ArtifactsUnavailable as exc:  # pragma: no cover - 방어
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    timeline = player.timeline
    summary.update(
        {
            "ticks": player.final_tick,
            "final_hash": timeline.final_hash,
            "scenario_id": timeline.world.scenario_id,
            "seed": timeline.world.seed,
            "time_limit_ticks": timeline.world.time_limit_ticks,
            "beachhead_ticks": timeline.world.beachhead_ticks,
            "metrics": _metrics(store),
            "speeds": [MIN_REPLAY_SPEED, 0.5, 1.0, 2.0, 4.0, MAX_REPLAY_SPEED],
            "protocol_version": PROTOCOL_VERSION,
        }
    )
    return summary


def _window(
    rows: tuple[dict[str, Any], ...], from_tick: int, to_tick: int | None
) -> list[dict[str, Any]]:
    selected = [
        row
        for row in rows
        if int(row.get("tick", 0)) >= from_tick
        and (to_tick is None or int(row.get("tick", 0)) <= to_tick)
    ]
    return selected[-LOG_LIMIT:]


def create_replay_app(
    store: ArtifactStore,
    *,
    dist: Path | str | None = None,
) -> FastAPI:
    """저장된 런 하나를 서빙하는 앱. `store`는 `runs/{id}`를 가리킨다."""
    player = ReplayPlayer(store)
    #: 그 교전의 좌석 모드(N-27). 라이브와 같은 좌석 스펙으로 관측을 보여 주려 매니페스트를 읽는다.
    seat_mode = (
        store.read_json("manifest.json").get("seat_mode") if store.exists("manifest.json") else None
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        # 첫 스크러빙이 느리지 않도록 앵커를 미리 만든다(실패해도 요청 시 만들어 진다).
        await asyncio.to_thread(player.world_at, player.final_tick)
        yield

    app = FastAPI(
        title=f"CommandGrid replay — {store.match_id}",
        version=f"0.1.0-protocol{PROTOCOL_VERSION}",
        lifespan=lifespan,
    )
    app.state.replay = player

    @app.get("/healthz")
    def healthz() -> dict[str, Any]:
        return {
            "status": "ok",
            "protocol_version": PROTOCOL_VERSION,
            "mode": "replay",
            "match_id": store.match_id,
            "ticks": player.final_tick,
        }

    @app.get("/replay")
    def get_meta(verify: bool = False) -> dict[str, Any]:
        return replay_meta(player, verify=verify)

    @app.get("/replay/map")
    def get_map() -> dict[str, Any]:
        return map_api.map_payload(player.world_at(0))

    @app.get("/replay/state")
    def get_state(
        tick: int = Query(0, ge=0),
        side: Side = "BLUE",
        view: ws.View = "spectator",
    ) -> dict[str, Any]:
        world = player.world_at(tick)
        return ws.state_message(
            world,
            side=side,
            view=view,
            console=console_api.replay_state(
                store, world, side=side, view=view, initial_world=player.world_at(0)
            ),
        )

    @app.get("/replay/snapshot")
    def get_snapshot(
        tick: int = Query(0, ge=0),
        side: Side = "BLUE",
        role: Role = "COMMANDER",
        formation_id: str | None = None,
    ) -> dict[str, Any]:
        """그 틱에 지휘관이 본 것 — 사령관 의도·허용 명령(웹 사이드 패널)."""
        world = player.world_at(tick)
        if seat_mode == "c2" and role == "COMMANDER":
            return c2_seat(side).snapshot(world).model_dump(mode="json")
        snapshot = build_snapshot(world, side, role, formation_id=formation_id)
        return snapshot.model_dump(mode="json")

    @app.get("/replay/events")
    def get_events(from_tick: int = Query(0, ge=0), to_tick: int | None = None) -> dict[str, Any]:
        rows = _window(store.read_events(), from_tick, to_tick)
        return {"events": rows, "count": len(rows), "from_tick": from_tick, "to_tick": to_tick}

    @app.get("/replay/orders")
    def get_orders(
        from_tick: int = Query(0, ge=0),
        to_tick: int | None = None,
        status: str | None = None,
    ) -> dict[str, Any]:
        rows = _window(store.read_orders(), from_tick, to_tick)
        if status is not None:
            rows = [row for row in rows if str(row.get("status")) == status]
        return {"orders": rows, "count": len(rows), "from_tick": from_tick, "to_tick": to_tick}

    @app.websocket("/replay/stream")
    async def stream(
        websocket: WebSocket,
        from_tick: int = 0,
        speed: float = 1.0,
        side: Side = "BLUE",
        view: ws.View = "spectator",
    ) -> None:
        await websocket.accept()
        initial_world = player.world_at(0)
        session = ws.StreamSession(
            side=side,
            view=view,
            console=lambda world: console_api.replay_state(
                store, world, side=side, view=view, initial_world=initial_world
            ),
        )
        tick = max(0, min(from_tick, player.final_tick))
        pace = 0.1 / min(MAX_REPLAY_SPEED, max(MIN_REPLAY_SPEED, speed))
        try:
            while True:
                world = await asyncio.to_thread(player.world_at, tick)
                for message in session.pull(world):
                    await websocket.send_json(message)
                if tick >= player.final_tick:
                    await websocket.send_json(session.final(world))
                    await websocket.send_json({"type": "replay_end", "tick": player.final_tick})
                    break
                await asyncio.sleep(pace)
                tick += 1
        except WebSocketDisconnect:
            return
        await websocket.close()

    static.mount_web(app, dist=dist)
    return app
