"""`cg` CLI — 매치 생성·실행·서빙, 리플레이 검증·리포트 (SPEC §9).

출력은 `typer.echo`만 쓴다(AGENTS §5.5). 헤드리스 실행은 기본이 가속(`speed = 0`)이고,
`--speed`로 실시간 배속을 줄 수 있다.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any

import typer
import uvicorn

from .core.ids import Side
from .harness.artifacts import ArtifactStore, render_report
from .harness.replay import verify_replay
from .harness.runner import (
    BLUE,
    RED,
    SCENE_KINDS,
    MatchConfig,
    MatchRunner,
    apply_agent_selectors,
    merge_agent_spec,
)
from .server.app import create_app
from .server.replay_app import create_replay_app
from .server.static import web_dist_path

PACKAGE = "commandgrid"

app = typer.Typer(help="CommandGrid — 결정론적 실시간 C2 워게임", no_args_is_help=True)
match_app = typer.Typer(help="매치 생성·실행·서빙", no_args_is_help=True)
replay_app = typer.Typer(help="리플레이 검증", no_args_is_help=True)
app.add_typer(match_app, name="match")
app.add_typer(replay_app, name="replay")


def _load_config(config: Path) -> MatchConfig:
    path = Path(config)
    if not path.is_file():
        raise typer.BadParameter(f"config not found: {path}")
    return MatchConfig.from_toml(path)


def _open_run(run: Path) -> ArtifactStore:
    path = Path(run)
    if not (path / "manifest.json").is_file():
        raise typer.BadParameter(f"not a run directory: {path}")
    return ArtifactStore.from_run_path(path)


def _apply_agent_options(
    config: MatchConfig,
    *,
    blue: str | None,
    red: str | None,
    blue_commander: str | None,
    blue_battalion: str | None,
    red_commander: str | None,
    red_battalion: str | None,
    scheduler_mode: str | None,
) -> MatchConfig:
    """CLI 선택자를 설정에 입힌다. 선택자가 잘못되면 `BadParameter`로 바꾸지 않고 그대로 올린다."""
    updated = apply_agent_selectors(config, blue=blue, red=red)
    sides = dict(updated.sides)
    per_role: tuple[tuple[Side, str, str | None], ...] = (
        (BLUE, "commander", blue_commander),
        (BLUE, "battalion", blue_battalion),
        (RED, "commander", red_commander),
        (RED, "battalion", red_battalion),
    )
    for side, role, selector in per_role:
        if selector is None:
            continue
        spec = sides[side]
        if role == "commander":
            sides[side] = spec.model_copy(
                update={"commander": merge_agent_spec(spec.commander, selector)}
            )
        else:
            sides[side] = spec.model_copy(
                update={"battalion": merge_agent_spec(spec.battalion, selector)}
            )
    updates: dict[str, Any] = {"sides": sides}
    if scheduler_mode is not None:
        updates["scheduler_mode"] = scheduler_mode
    return updated.model_copy(update=updates)


def _agent_label(spec: Any) -> str:
    """설정을 한 줄로. 키·URL은 절대 출력하지 않는다(N-13)."""
    if spec.adapter == "rulebot":
        return "rulebot"
    model = spec.model or "(model 없음)"
    return f"llm:{model}"


@app.command("version")
def version() -> None:
    """패키지 이름과 프로토콜 버전을 출력한다."""
    from .core.ids import PROTOCOL_VERSION

    typer.echo(f"{PACKAGE} protocol v{PROTOCOL_VERSION}")


@match_app.command("new")
def match_new(
    config: Annotated[Path, typer.Option("--config", "-c", help="match.toml 경로")],
    blue_agent: Annotated[
        str | None,
        typer.Option("--blue-agent", help="BLUE 어댑터 선택자(rulebot, openai:gpt-4o-mini, ...)"),
    ] = None,
    red_agent: Annotated[str | None, typer.Option("--red-agent", help="RED 어댑터 선택자")] = None,
) -> None:
    """설정을 검증하고 매치를 만들기만 한다(실행하지 않는다)."""
    cfg = _apply_agent_options(
        _load_config(config),
        blue=blue_agent,
        red=red_agent,
        blue_commander=None,
        blue_battalion=None,
        red_commander=None,
        red_battalion=None,
        scheduler_mode=None,
    )
    world = cfg.to_world()
    typer.echo(f"match_id            {world.match_id}")
    typer.echo(f"scenario            {world.scenario_id} (seed {world.seed})")
    typer.echo(f"time_limit_ticks    {world.time_limit_ticks}")
    typer.echo(f"beachhead_ticks     {world.beachhead_ticks}")
    typer.echo(
        f"units               BLUE {len(world.units_of('BLUE'))} / RED {len(world.units_of('RED'))}"
    )
    typer.echo(f"objectives          {', '.join(o.objective_id for o in world.objectives)}")
    typer.echo(f"static_context_id   {world.static_context_id()}")
    typer.echo(f"initial_state_hash  {world.state_hash()}")
    for side in (BLUE, RED):
        side_spec = cfg.sides[side]
        typer.echo(
            f"agent {side:<11} commander={_agent_label(side_spec.commander)} "
            f"battalion={_agent_label(side_spec.battalion)}"
        )


@match_app.command("run")
def match_run(
    config: Annotated[Path, typer.Option("--config", "-c", help="match.toml 경로")],
    seed: Annotated[int | None, typer.Option(help="설정의 시드를 덮어쓴다")] = None,
    ticks: Annotated[int | None, typer.Option(help="이 틱에서 멈춘다(중단으로 기록)")] = None,
    speed: Annotated[float | None, typer.Option(help="0 = 가속, 0 < 배속 <= 8")] = None,
    pacing_ms: Annotated[
        int | None, typer.Option("--pacing-ms", help="틱 하나의 벽시계 ms (기본 100)")
    ] = None,
    runs_dir: Annotated[Path, typer.Option("--runs-dir", help="아티팩트 루트")] = Path("runs"),
    no_record: Annotated[
        bool, typer.Option("--no-record", help="아티팩트를 남기지 않는다")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="결과를 JSON으로 출력")] = False,
    blue_agent: Annotated[
        str | None,
        typer.Option(
            "--blue-agent",
            help="BLUE 사령관·부대장 선택자: rulebot | PROVIDER:MODEL[@BASE_URL]",
        ),
    ] = None,
    red_agent: Annotated[
        str | None, typer.Option("--red-agent", help="RED 사령관·부대장 선택자")
    ] = None,
    blue_commander_agent: Annotated[
        str | None, typer.Option("--blue-commander-agent", help="BLUE 사령관만 바꾼다")
    ] = None,
    blue_battalion_agent: Annotated[
        str | None, typer.Option("--blue-battalion-agent", help="BLUE 부대장만 바꾼다")
    ] = None,
    red_commander_agent: Annotated[
        str | None, typer.Option("--red-commander-agent", help="RED 사령관만 바꾼다")
    ] = None,
    red_battalion_agent: Annotated[
        str | None, typer.Option("--red-battalion-agent", help="RED 부대장만 바꾼다")
    ] = None,
    scheduler_mode: Annotated[
        str | None,
        typer.Option(
            "--scheduler-mode", help="inline | threaded (LLM이 있으면 threaded가 강제된다)"
        ),
    ] = None,
) -> None:
    """헤드리스로 매치를 돌리고 `runs/{match_id}/`에 아티팩트를 남긴다."""
    cfg = _apply_agent_options(
        _load_config(config),
        blue=blue_agent,
        red=red_agent,
        blue_commander=blue_commander_agent,
        blue_battalion=blue_battalion_agent,
        red_commander=red_commander_agent,
        red_battalion=red_battalion_agent,
        scheduler_mode=scheduler_mode,
    )
    overrides: dict[str, Any] = {}
    if seed is not None:
        overrides["seed"] = seed
    if speed is not None:
        overrides["speed"] = speed
    if pacing_ms is not None:
        overrides["pacing_ms"] = pacing_ms
    if no_record:
        overrides["record"] = False
    if overrides:
        cfg = cfg.model_copy(update=overrides)

    runner = MatchRunner(cfg, artifacts_root=runs_dir)
    result = runner.run(max_ticks=ticks)
    if as_json:
        typer.echo(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
        return
    payload = result.as_dict()
    typer.echo(f"match_id    {payload['match_id']}")
    typer.echo(f"result      {payload['winner'] or 'draw'} ({payload['end_reason']})")
    typer.echo(f"score       BLUE {payload['score']['BLUE']} : RED {payload['score']['RED']}")
    typer.echo(f"ticks       {payload['ticks']} ({payload['ticks'] / 10:.1f}s simulated)")
    typer.echo(f"state_hash  {payload['state_hash']}")
    typer.echo(f"artifacts   {payload['artifacts'] or '(not recorded)'}")


@match_app.command("serve")
def match_serve(
    config: Annotated[Path, typer.Option("--config", "-c", help="match.toml 경로")],
    host: Annotated[str | None, typer.Option(help="바인드 호스트")] = None,
    port: Annotated[int | None, typer.Option(help="바인드 포트")] = None,
    runs_dir: Annotated[Path, typer.Option("--runs-dir", help="아티팩트 루트")] = Path("runs"),
    web_dist: Annotated[
        Path | None, typer.Option("--web-dist", help="빌드된 웹 UI(기본 web/dist)")
    ] = None,
) -> None:
    """서버와 웹 UI를 띄운다. 매치는 화면에서(또는 `POST /matches`로) 만든다."""
    cfg = _load_config(config)
    bind_host = host or cfg.server.host
    bind_port = port or cfg.server.port
    served = web_dist_path(web_dist) is not None
    typer.echo(f"CommandGrid serving on http://{bind_host}:{bind_port}")
    typer.echo(
        f"  web      GET  /            "
        f"({'web/dist' if served else '빌드 없음 — cd web && npm run build'})"
    )
    typer.echo("  health   GET  /healthz")
    typer.echo(f"  matches  POST /matches  (scenario {cfg.scenario}, seed {cfg.seed})")
    uvicorn.run(create_app(runs_root=runs_dir, web_dist=web_dist), host=bind_host, port=bind_port)


@replay_app.command("verify")
def replay_verify(
    run: Annotated[Path, typer.Argument(help="runs/{match_id} 경로")],
    as_json: Annotated[bool, typer.Option("--json", help="결과를 JSON으로 출력")] = False,
) -> None:
    """명령·잠금 로그로 해시 체인을 재생해 검증한다(P1-7)."""
    verification = verify_replay(_open_run(run))
    if as_json:
        typer.echo(json.dumps(verification.as_dict(), ensure_ascii=False, indent=2))
    else:
        verdict = "OK" if verification.ok else "MISMATCH"
        typer.echo(f"{verdict}  {verification.reason}")
        typer.echo(f"checked {verification.checked_hashes} hashes up to tick {verification.ticks}")
        if not verification.ok:
            typer.echo(f"first mismatch tick {verification.first_mismatch_tick}")
            typer.echo(f"  expected {verification.expected}")
            typer.echo(f"  actual   {verification.actual}")
    if not verification.ok:
        raise typer.Exit(code=1)


@replay_app.command("serve")
def replay_serve(
    run: Annotated[Path, typer.Argument(help="runs/{match_id} 경로")],
    host: Annotated[str, typer.Option(help="바인드 호스트")] = "127.0.0.1",
    port: Annotated[int, typer.Option(help="바인드 포트")] = 8081,
    web_dist: Annotated[
        Path | None, typer.Option("--web-dist", help="빌드된 웹 UI(기본 web/dist)")
    ] = None,
) -> None:
    """저장된 매치를 리플레이 웹 UI로 서빙한다(스크러빙·이벤트·명령 로그)."""
    store = _open_run(run)
    summary = create_replay_app(store, dist=web_dist)
    served = web_dist_path(web_dist) is not None
    typer.echo(f"CommandGrid replay {store.match_id} on http://{host}:{port}")
    typer.echo(
        f"  web      GET  /            "
        f"({'web/dist' if served else '빌드 없음 — cd web && npm run build'})"
    )
    typer.echo("  meta     GET  /replay")
    typer.echo("  state    GET  /replay/state?tick=<tick>")
    typer.echo("  stream   WS   /replay/stream?from_tick=<tick>&speed=1")
    uvicorn.run(summary, host=host, port=port)


@app.command("report")
def report(run: Annotated[Path, typer.Argument(help="runs/{match_id} 경로")]) -> None:
    """저장된 결과·지표로 `report.md`를 다시 쓴다."""
    store = _open_run(run)
    manifest = store.read_json("manifest.json")
    result = store.read_json("result.json")
    metrics = store.read_json("metrics.json")
    scenes = [
        {"tick": event["tick"], "kind": event["kind"], "summary": event.get("summary", "")}
        for event in store.read_events()
        if event.get("kind") in SCENE_KINDS
    ][:6]
    path = store.write_report(
        render_report(manifest=manifest, result=result, metrics=metrics, scenes=scenes)
    )
    typer.echo(f"report rewritten: {path}")
