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
from .evals.gate import RealGate, RealGateError
from .evals.matrix import SuiteBudgetSpec, SuiteSpec, parse_seeds, slug
from .evals.report import SuiteReport, write_report
from .evals.runner import EvalRunner
from .harness.approval import verify_approval
from .harness.artifacts import ArtifactStore, render_report
from .harness.replay import verify_replay
from .harness.runner import (
    BLUE,
    DEFAULT_BATTALION,
    RED,
    SCENE_KINDS,
    MatchConfig,
    MatchConfigError,
    MatchRunner,
    agent_spec_for,
    apply_agent_selectors,
    merge_agent_spec,
)
from .harness.seat import seats_for
from .harness.verify import recompute_credit, verify_routing
from .server.app import create_app
from .server.replay_app import create_replay_app
from .server.static import web_dist_path

PACKAGE = "commandgrid"

app = typer.Typer(help="CommandGrid — 결정론적 실시간 C2 워게임", no_args_is_help=True)
match_app = typer.Typer(help="매치 생성·실행·서빙", no_args_is_help=True)
replay_app = typer.Typer(help="리플레이 검증", no_args_is_help=True)
eval_app = typer.Typer(help="Evals — 모델·룰봇 비교 스위트", no_args_is_help=True)
app.add_typer(match_app, name="match")
app.add_typer(replay_app, name="replay")
app.add_typer(eval_app, name="eval")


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
    seat_mode: str | None = None,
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
    if seat_mode is not None:
        updates["seat_mode"] = seat_mode
    return updated.model_copy(update=updates)


def _seat_labels(config: MatchConfig, side: Side) -> str:
    """진영 하나의 좌석을 한 줄로 — 좌석이 하나뿐이라는 사실이 출력에 드러난다(N-27)."""
    seats = seats_for(side, config.seat_mode, formation_id=None)
    labels = []
    for seat in seats:
        spec = agent_spec_for(config.sides[side], seat)
        labels.append(f"{seat.seat_id}({_agent_label(spec)}, {seat.cadence_ticks}틱)")
    return ", ".join(labels)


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
        typer.Option("--blue-agent", help="BLUE 어댑터 선택자(rulebot | llm[:MODEL][@BASE_URL])"),
    ] = None,
    red_agent: Annotated[str | None, typer.Option("--red-agent", help="RED 어댑터 선택자")] = None,
    seat_mode: Annotated[
        str | None,
        typer.Option(
            "--seat-mode",
            help="c2 = 진영당 TOC-C2 1좌석(기본) | legacy = 3좌석 대조군",
        ),
    ] = None,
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
        seat_mode=seat_mode,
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
    typer.echo(f"seat_mode           {cfg.seat_mode}")
    for side in (BLUE, RED):
        typer.echo(f"seats {side:<12} {_seat_labels(cfg, side)}")
    if cfg.seat_mode == "c2" and any(
        cfg.sides[side].battalion != DEFAULT_BATTALION for side in (BLUE, RED)
    ):
        typer.echo(
            "  (c2 좌석 모드: [side.*].battalion 설정은 쓰지 않는다 — 대조군은 --seat-mode legacy)"
        )


@match_app.command("run")
def match_run(
    config: Annotated[Path, typer.Option("--config", "-c", help="match.toml 경로")],
    seed: Annotated[int | None, typer.Option(help="설정의 시드를 덮어쓴다")] = None,
    scenario: Annotated[
        str | None,
        typer.Option("--scenario", help="시나리오 ID (sc-east-coast-01 | sc-ridge-defense-01)"),
    ] = None,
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
            help="BLUE 사령관·부대장 선택자: rulebot | llm[:MODEL][@BASE_URL]",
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
    seat_mode: Annotated[
        str | None,
        typer.Option(
            "--seat-mode",
            help="c2 = 진영당 TOC-C2 1좌석(기본) | legacy = 3좌석 대조군",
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
        seat_mode=seat_mode,
    )
    overrides: dict[str, Any] = {}
    if seed is not None:
        overrides["seed"] = seed
    if scenario is not None:
        overrides["scenario"] = scenario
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


@replay_app.command("routing")
def replay_routing(
    run: Annotated[Path, typer.Argument(help="runs/{match_id} 경로")],
    as_json: Annotated[bool, typer.Option("--json", help="결과를 JSON으로 출력")] = False,
) -> None:
    """`routing.jsonl` ↔ `orders.jsonl` ↔ `credit.{SIDE}.jsonl` 조인을 검증한다(P4-4, 부록 B)."""
    verification = verify_routing(_open_run(run))
    if as_json:
        typer.echo(json.dumps(verification.as_dict(), ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{'OK' if verification.ok else 'BROKEN'}  routing rows {verification.rows}")
        for side, count in sorted(verification.decisions.items()):
            typer.echo(f"  {side}  decisions {count}")
        for problem in verification.problems:
            typer.echo(f"  ! {problem}")
    if not verification.ok:
        raise typer.Exit(code=1)


@replay_app.command("credit")
def replay_credit(
    run: Annotated[Path, typer.Argument(help="runs/{match_id} 경로")],
    as_json: Annotated[bool, typer.Option("--json", help="결과를 JSON으로 출력")] = False,
) -> None:
    """라우팅 행으로 결정 경계를 되살려 신용을 **재계산**하고 저장본과 비교한다(설계 §9.6)."""
    recheck = recompute_credit(_open_run(run))
    if as_json:
        typer.echo(json.dumps(recheck.as_dict(), ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{'OK' if recheck.ok else 'MISMATCH'}  {recheck.reason}")
        for side, count in sorted(recheck.rows.items()):
            diff = recheck.mismatched.get(side)
            typer.echo(f"  {side}  rows {count}  {'match' if diff is None else diff}")
    if not recheck.ok:
        raise typer.Exit(code=1)


@replay_app.command("approval")
def replay_approval(
    run: Annotated[Path, typer.Argument(help="runs/{match_id} 경로")],
    as_json: Annotated[bool, typer.Option("--json", help="결과를 JSON으로 출력")] = False,
) -> None:
    """`operator.jsonl`·`coa.{SIDE}.jsonl`·`routing.jsonl`의 승인 감사가 맞는지 본다(P4-6).

    보류 항 하나에 종결 이벤트가 정확히 하나인지, 라우팅 행의 `approval_held` 합이 `held` 감사 행
    수와 같은지, `coa_id` 조인이 실재하는지를 확인한다(설계 §4.5·§13 P4-6).
    """
    verification = verify_approval(_open_run(run))
    if as_json:
        typer.echo(json.dumps(verification.as_dict(), ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{'OK' if verification.ok else 'BROKEN'}  approval audit")
        typer.echo(f"  held {verification.held}  resolved {verification.resolved}")
        typer.echo(f"  coa rows {verification.coa_rows}")
        for problem in verification.problems:
            typer.echo(f"  ! {problem}")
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


# ---------- Evals (SPEC §8) ----------

#: CLI에서 `--seeds`·`--tournament`를 받을 때 쓰는 기본값(SPEC §8.1 n = 20).
DEFAULT_SEEDS = "7-26"


def _matchup_payload(
    *,
    name: str,
    blue: str,
    red: str,
    human: str | None = None,
    human_side: str | None = None,
    human_at: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"name": name, "blue": blue.strip(), "red": red.strip()}
    if human is not None:
        payload["human"] = human
    if human_side is not None:
        payload["human_side"] = human_side.upper()
    if human_at is not None:
        payload["human_at_ticks"] = [int(part) for part in human_at.split(",") if part.strip()]
    return payload


def _build_suite(
    *,
    matrix: Path | None,
    blue_agent: str | None,
    red_agent: str | None,
    tournament: str | None,
    seeds: str | None,
    ticks: int | None,
    beachhead_ticks: int | None,
    swap: bool | None,
    human: str | None,
    human_side: str | None,
    human_at: str | None,
    speed: float | None,
    pacing_ms: int | None,
    evidence: str | None,
    real: bool | None,
    max_usd: float | None,
    price_in: int | None,
    price_out: int | None,
    suite_id: str | None,
) -> SuiteSpec:
    """매트릭스 TOML 위에 CLI 인자를 입힌다. 우선순위는 CLI > 파일 > 기본값."""
    base = SuiteSpec.from_toml(matrix) if matrix is not None else SuiteSpec()
    data = base.model_dump()
    if suite_id is not None:
        data["id"] = suite_id
    if seeds is not None:
        data["seeds"] = list(parse_seeds(seeds))
    if ticks is not None:
        data["ticks"] = ticks
    if beachhead_ticks is not None:
        data["beachhead_ticks"] = beachhead_ticks
    if swap is not None:
        data["swap"] = swap
    if speed is not None:
        data["speed"] = speed
    if pacing_ms is not None:
        data["pacing_ms"] = pacing_ms
    if evidence is not None:
        data["evidence"] = evidence
    if real is not None:
        data["real"] = real
    if tournament is not None:
        data["tournament"] = [agent.strip() for agent in tournament.split(",") if agent.strip()]
        data["matchups"] = []
    elif blue_agent is not None or red_agent is not None:
        blue = blue_agent or "rulebot"
        red = red_agent or "rulebot"
        data["matchups"] = [
            _matchup_payload(
                name=f"{slug(blue, limit=18)}-vs-{slug(red, limit=18)}",
                blue=blue,
                red=red,
                human=human,
                human_side=human_side,
                human_at=human_at,
            )
        ]
    elif human is not None or human_side is not None or human_at is not None:
        data["matchups"] = [
            {
                **matchup,
                "human": human if human is not None else matchup["human"],
                "human_side": (human_side or str(matchup["human_side"])).upper(),
                "human_at_ticks": (
                    [int(part) for part in human_at.split(",") if part.strip()]
                    if human_at is not None
                    else matchup["human_at_ticks"]
                ),
            }
            for matchup in base.model_dump()["matchups"]
        ]
    if not data["matchups"] and not data["tournament"]:
        data["matchups"] = [
            _matchup_payload(name="rulebot-vs-rulebot", blue="rulebot", red="rulebot")
        ]
    budget = dict(data["budget"])
    if max_usd is not None:
        budget["max_usd"] = max_usd
    if price_in is not None:
        budget["price_usd_milli_per_1k_in"] = price_in
    if price_out is not None:
        budget["price_usd_milli_per_1k_out"] = price_out
    data["budget"] = SuiteBudgetSpec.model_validate(budget).model_dump()
    return SuiteSpec.model_validate(data)


def _winner_label(row: Any) -> str:
    """승자를 좌석까지 붙여 보여 준다 — 자기 대전에서 `rulebot`만 보이면 어느 쪽인지 모른다."""
    if row.winner_side is None:
        return "draw"
    return f"{row.winner_agent}@{row.winner_side}"


def _ci_text(low: float, high: float) -> str:
    return f"{low:.2f}-{high:.2f}"


def _echo_report(report: SuiteReport, *, json_path: Path, md_path: Path) -> None:
    """스위트 요약표. 수치 옆에 항상 n·시드·스왑을 붙인다(AGENTS §6.1)."""
    meta = report.meta
    typer.echo(
        f"suite {meta.suite_id}  [{meta.evidence}]  scenario {meta.scenario}"
        f"  seeds {meta.seed_range} (n={meta.n_seeds})  swap={'yes' if meta.swap else 'no'}"
    )
    typer.echo(
        f"ticks {meta.ticks}  speed {meta.speed:g}  human {meta.human_track}"
        f"  real={'yes' if report.gate.real else 'no'}"
        f"  budget {report.budget.spent_usd:.4f}/{report.budget.limit_usd or '—'} USD"
        f"  wall {meta.duration_wall_seconds:.1f}s"
    )
    header = (
        f"{'matchup':<32} {'n':>3} {'A wins':>6} {'B wins':>6} {'draw':>4} "
        f"{'win_rate(A)':>16} {'ticks':>7} {'valid':>6} {'tokens_in':>9} "
        f"{'cache':>5} {'lat_ms':>7} {'cost':>8}"
    )
    typer.echo(header)
    typer.echo("-" * len(header))
    for summary in report.matchups:
        if summary.n == 0:
            typer.echo(f"{summary.name:<32} {0:>3} (budget stop — not run)")
            continue
        typer.echo(
            f"{summary.name:<32} {summary.n:>3} {summary.wins.get(summary.a_agent, 0):>6} "
            f"{summary.wins.get(summary.b_agent, 0):>6} {summary.draws:>4} "
            f"{summary.a_win_rate:>7.2f} "
            f"({_ci_text(summary.a_win_rate_ci.low, summary.a_win_rate_ci.high)})"
            f" {summary.ticks.mean or 0:>7.0f} {summary.order_validity.mean or 0:>6.3f} "
            f"{summary.tokens_in:>9} {summary.cache_hit_ratio:>5.2f} "
            f"{summary.model_latency_ms_avg:>7.0f} {summary.cost_usd:>8.4f}"
        )
    for note in report.notes:
        typer.echo(f"note  {note}")
    typer.echo(f"report  {json_path}")
    typer.echo(f"report  {md_path}")


@eval_app.command("run")
def eval_run(
    matrix: Annotated[
        Path | None, typer.Option("--matrix", "-m", help="스위트 TOML (evals/smoke.toml)")
    ] = None,
    blue_agent: Annotated[
        str | None,
        typer.Option("--blue-agent", help="BLUE 선택자(rulebot | llm[:MODEL][@BASE_URL])"),
    ] = None,
    red_agent: Annotated[str | None, typer.Option("--red-agent", help="RED 선택자")] = None,
    tournament: Annotated[
        str | None, typer.Option("--tournament", help="참가자 목록(쉼표) — 모든 짝을 양 좌석으로")
    ] = None,
    seeds: Annotated[
        str | None, typer.Option(help="시드: '7-26' 또는 '7,8,9' (기본 7-26 = n 20)")
    ] = None,
    ticks: Annotated[int | None, typer.Option(help="틱 상한(기본 27000)")] = None,
    beachhead_ticks: Annotated[
        int | None, typer.Option("--beachhead-ticks", help="상륙 국면 길이(짧은 게이트는 압축)")
    ] = None,
    swap: Annotated[
        bool | None, typer.Option("--swap/--no-swap", help="진영 스왑(기본 켜짐)")
    ] = None,
    human: Annotated[
        str | None, typer.Option(help="인간 트랙: none | scripted (스크립트 파일럿)")
    ] = None,
    human_side: Annotated[str | None, typer.Option("--human-side", help="BLUE | RED")] = None,
    human_at: Annotated[
        str | None, typer.Option("--human-at", help="개입 틱(쉼표). 예: 60,240")
    ] = None,
    speed: Annotated[float | None, typer.Option(help="배속(0=가속, LLM은 1 이상)")] = None,
    pacing_ms: Annotated[
        int | None, typer.Option("--pacing-ms", help="틱 하나의 벽시계 ms")
    ] = None,
    allow_real: Annotated[
        bool, typer.Option("--allow-real", help="실 모델 호출 허용(CG_ALLOW_REAL=1과 같다)")
    ] = False,
    max_usd: Annotated[
        float | None, typer.Option("--max-usd", help="스위트 지출 상한(USD). 실측은 필수")
    ] = None,
    evidence: Annotated[
        str | None, typer.Option(help="증거 등급 T0 | T2 (T2는 실측 + 게이트 통과만)")
    ] = None,
    real: Annotated[
        bool | None,
        typer.Option("--real/--stub", help="실 모델인가(스텁 엔드포인트 테스트는 --stub)"),
    ] = None,
    price_in: Annotated[
        int | None, typer.Option("--price-in", help="입력 단가(1/1000 USD / 1k 토큰)")
    ] = None,
    price_out: Annotated[
        int | None, typer.Option("--price-out", help="출력 단가(1/1000 USD / 1k 토큰)")
    ] = None,
    suite_id: Annotated[str | None, typer.Option("--suite-id", help="스위트 이름")] = None,
    out: Annotated[Path, typer.Option("--out", help="리포트 디렉터리")] = Path("evals"),
    runs_dir: Annotated[Path, typer.Option("--runs-dir", help="매치 아티팩트 루트")] = Path(
        "runs/evals"
    ),
    as_json: Annotated[bool, typer.Option("--json", help="리포트 JSON을 출력")] = False,
) -> None:
    """스위트(매치업 x 시드 x 좌석)를 돌리고 `report.json`·`report.md`를 쓴다."""
    spec = _build_suite(
        matrix=matrix,
        blue_agent=blue_agent,
        red_agent=red_agent,
        tournament=tournament,
        seeds=seeds,
        ticks=ticks,
        beachhead_ticks=beachhead_ticks,
        swap=swap,
        human=human,
        human_side=human_side,
        human_at=human_at,
        speed=speed,
        pacing_ms=pacing_ms,
        evidence=evidence,
        real=real,
        max_usd=max_usd,
        price_in=price_in,
        price_out=price_out,
        suite_id=suite_id,
    )
    _execute_suite(
        spec,
        allow_real=allow_real,
        out=out,
        runs_dir=runs_dir,
        matrix_label=None if matrix is None else str(matrix),
        as_json=as_json,
    )


@eval_app.command("compare")
def eval_compare(
    a: Annotated[str, typer.Option("--a", help="A 선택자(rulebot | llm[:MODEL][@BASE_URL])")],
    b: Annotated[str, typer.Option("--b", help="B 선택자")],
    seeds: Annotated[str | None, typer.Option(help="시드: '7-26' 또는 '7,8,9'")] = None,
    ticks: Annotated[int | None, typer.Option(help="틱 상한")] = None,
    beachhead_ticks: Annotated[int | None, typer.Option("--beachhead-ticks")] = None,
    swap: Annotated[bool | None, typer.Option("--swap/--no-swap")] = None,
    human: Annotated[str | None, typer.Option(help="인간 트랙: none | scripted")] = None,
    human_at: Annotated[str | None, typer.Option("--human-at")] = None,
    speed: Annotated[float | None, typer.Option(help="배속(0=가속)")] = None,
    pacing_ms: Annotated[int | None, typer.Option("--pacing-ms")] = None,
    allow_real: Annotated[bool, typer.Option("--allow-real")] = False,
    max_usd: Annotated[float | None, typer.Option("--max-usd")] = None,
    evidence: Annotated[str | None, typer.Option(help="T0 | T2")] = None,
    real: Annotated[bool | None, typer.Option("--real/--stub")] = None,
    price_in: Annotated[int | None, typer.Option("--price-in")] = None,
    price_out: Annotated[int | None, typer.Option("--price-out")] = None,
    out: Annotated[Path, typer.Option("--out")] = Path("runs/evals/compare"),
    runs_dir: Annotated[Path, typer.Option("--runs-dir")] = Path("runs/evals"),
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """A vs B 한 매치업만 진영을 바꿔 가며 돌리고 승률·효율을 비교한다."""
    spec = _build_suite(
        matrix=None,
        blue_agent=a,
        red_agent=b,
        tournament=None,
        seeds=seeds if seeds is not None else "7-10",
        ticks=ticks,
        beachhead_ticks=beachhead_ticks,
        swap=swap,
        human=human,
        human_side=None,
        human_at=human_at,
        speed=speed,
        pacing_ms=pacing_ms,
        evidence=evidence,
        real=real,
        max_usd=max_usd,
        price_in=price_in,
        price_out=price_out,
        suite_id=f"{slug(a, limit=18)}-vs-{slug(b, limit=18)}",
    )
    _execute_suite(
        spec,
        allow_real=allow_real,
        out=out,
        runs_dir=runs_dir,
        matrix_label=None,
        as_json=as_json,
    )


def _execute_suite(
    spec: SuiteSpec,
    *,
    allow_real: bool,
    out: Path,
    runs_dir: Path,
    matrix_label: str | None,
    as_json: bool,
) -> None:
    """게이트 → 실행 → 리포트. 실패는 코드로 구분한다(2 = 게이트, 1 = 설정)."""
    gate = RealGate.resolve(allow_real=True if allow_real else None)
    runner = EvalRunner(
        spec,
        gate=gate,
        runs_root=runs_dir,
        suite_file=matrix_label,
        out_label=str(out),
        on_match=(
            None
            if as_json
            else lambda row: typer.echo(
                f"match {row.match_id:<28} seed {row.seed:>3} "
                f"winner {_winner_label(row):<24}"
                f" ticks {row.ticks:>6} validity {row.order_validity:.3f}"
                f" cost {row.cost_usd:.4f}"
            )
        ),
    )
    try:
        result = runner.run()
    except RealGateError as exc:
        typer.echo("실측 게이트에서 멈췄습니다.", err=True)
        typer.echo(f"  {exc}", err=True)
        raise typer.Exit(code=2) from exc
    except (ValueError, MatchConfigError) as exc:
        typer.echo(f"설정 오류: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    json_path, md_path = write_report(result.report, out)
    if as_json:
        typer.echo(json.dumps(result.report.model_dump(mode="json"), ensure_ascii=False, indent=2))
        return
    _echo_report(result.report, json_path=json_path, md_path=md_path)


# ---------------------------------------------------------------------------
# 작전 평가(OPEVAL) — 시즌·평가표·진단·게이트·승격·롤백 (설계 §11.5, P4-8)
# ---------------------------------------------------------------------------

opeval_app = typer.Typer(
    help="작전 평가(OPEVAL) — 시즌·평가표·진단·게이트·롤백", no_args_is_help=True
)
app.add_typer(opeval_app, name="opeval")
#: `cg league`는 별칭이다(§2.3 — 내부 이름은 두고 말은 지휘통제로).
app.add_typer(opeval_app, name="league")

DEFAULT_AGENTS_ROOT = Path("opeval/agents")
DEFAULT_SEASONS_ROOT = Path("opeval/seasons")
DEFAULT_OPEVAL_RUNS = Path("runs/opeval")


def _resolve_season(value: str | Path) -> Path:
    """`--season`은 시즌 파일 경로이거나 시즌 id다(`s-2026-12-a`)."""
    path = Path(value)
    if path.is_file():
        return path
    candidate = DEFAULT_SEASONS_ROOT / str(value) / "season.toml"
    if candidate.is_file():
        return candidate
    raise typer.BadParameter(f"season not found: {value}")


def _gate_path_for(candidate: str, *, seasons_root: Path = DEFAULT_SEASONS_ROOT) -> Path | None:
    """후보의 `gate.json` — 시즌 디렉터리에서 유일하게 찾는다(여럿이면 사람이 지정한다)."""
    matches = sorted(seasons_root.glob(f"*/generations/{candidate}/gate.json"))
    if len(matches) == 1:
        return matches[0]
    return None


def _season_runner(
    spec: Any,
    *,
    agents_root: Path,
    runs_root: Path,
    allow_real: bool,
    max_usd: float | None,
) -> Any:
    from .evals.opeval.season import SeasonRunner

    gate = RealGate.resolve(allow_real=True if allow_real else None, max_usd=max_usd)
    return SeasonRunner(spec, agents_root=agents_root, runs_root=runs_root, gate=gate)


def _write_season_artifacts(out: Path, result: Any, report: Any) -> None:
    """`season.json`·`table.json`·`table.md`·`moe.json` — 모두 벽시계 없는 바이트."""
    from .evals.opeval.season import write_result
    from .evals.opeval.table import build_table, write_moe, write_table

    write_result(out, result)
    write_table(out, build_table(result, report))
    write_moe(out, result)


@opeval_app.command("run")
def opeval_run(
    season: Annotated[str, typer.Option("--season", help="시즌 파일 또는 시즌 id")],
    candidate: Annotated[
        str | None, typer.Option("--candidate", help="후보 세대 이름(기본은 포인터 세대)")
    ] = None,
    agents_root: Annotated[
        Path, typer.Option("--agents-root", help="번들 루트")
    ] = DEFAULT_AGENTS_ROOT,
    runs_root: Annotated[
        Path, typer.Option("--runs-root", help="교전 아티팩트 루트")
    ] = DEFAULT_OPEVAL_RUNS,
    out: Annotated[Path | None, typer.Option("--out", help="시즌 산출물 디렉터리")] = None,
    allow_real: Annotated[bool, typer.Option("--allow-real", help="실 모델 호출 허용")] = False,
    max_usd: Annotated[float | None, typer.Option("--max-usd", help="시즌 지출 상한(USD)")] = None,
    as_json: Annotated[bool, typer.Option("--json", help="시즌 요약을 JSON으로 출력")] = False,
) -> None:
    """시즌을 돌리고 평가표·MOE를 쓴다(사다리·앵커·짝 시드)."""
    from .evals.opeval.gate import early_elimination
    from .evals.opeval.season import SeasonError, SeasonSpec

    path = _resolve_season(season)
    try:
        spec = SeasonSpec.from_toml(path)
        runner = _season_runner(
            spec,
            agents_root=agents_root,
            runs_root=runs_root,
            allow_real=allow_real,
            max_usd=max_usd,
        )
        result = runner.run(candidate=candidate, early_stop=early_elimination)
    except (SeasonError, RealGateError, ValueError) as exc:
        typer.echo(f"시즌을 시작할 수 없습니다: {exc}", err=True)
        raise typer.Exit(code=2 if isinstance(exc, RealGateError) else 1) from exc
    target = out or path.parent
    _write_season_artifacts(target, result, None)
    if as_json:
        typer.echo(json.dumps(result.as_dict(), ensure_ascii=False, indent=2))
        return
    typer.echo(f"시즌 {spec.id} · provider_mode {spec.provider_mode} · 시나리오 {spec.scenario}")
    typer.echo(
        f"  참가자 {result.entrant.bundle_id} g{result.entrant.generation:03d} "
        f"({result.entrant.bundle_hash})"
    )
    for rung in result.rungs:
        evol = rung.stats("evol")
        hold = rung.stats("holdout")
        typer.echo(
            f"  rung {rung.rung} n={rung.n} | evol n={evol.n} "
            f"entrant {evol.entrant_rate:.3f} anchor {evol.anchor_rate:.3f} "
            f"| holdout n={hold.n} entrant {hold.entrant_rate:.3f} "
            f"anchor {hold.anchor_rate:.3f}"
        )
    if result.truncated:
        typer.echo(f"  예산으로 중단: {result.stopped_reason} — n은 실제로 돈 교전 수다")
    typer.echo(f"  산출물 {target}/season.json · table.json · table.md · moe.json")
    typer.echo("  승격 판정은 `cg opeval gate` — 평가표만으로는 승격하지 않는다(N-24).")


@opeval_app.command("table")
def opeval_table(
    season: Annotated[str, typer.Option("--season", help="시즌 파일 또는 시즌 id")],
) -> None:
    """저장된 `table.json`으로 `table.md`를 다시 쓴다."""
    from .evals.opeval.table import render_markdown

    out = _resolve_season(season).parent
    json_path = out / "table.json"
    if not json_path.is_file():
        typer.echo(f"table.json이 없습니다: {json_path} — 먼저 `cg opeval run`", err=True)
        raise typer.Exit(code=1)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    md_path = out / "table.md"
    md_path.write_text(render_markdown(payload), encoding="utf-8")
    typer.echo(f"{md_path}")


@opeval_app.command("diagnose")
def opeval_diagnose(
    season: Annotated[str, typer.Option("--season", help="시즌 파일 또는 시즌 id")],
    bundle: Annotated[str, typer.Option("--bundle", help="번들 id")],
    candidate: Annotated[
        str | None, typer.Option("--candidate", help="진단할 후보 세대(기본은 포인터 세대)")
    ] = None,
    apply_count: Annotated[
        int, typer.Option("--apply", help="제안을 후보 세대로 적용할 개수(0 = 제안만)")
    ] = 0,
    agents_root: Annotated[Path, typer.Option("--agents-root")] = DEFAULT_AGENTS_ROOT,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """리플렉터 진단·제안 — `--apply`면 후보 세대를 만든다(적용 또는 거부)."""
    from .evals.opeval.bundle import BundleError, resolve_bundle
    from .evals.opeval.evolver import evolve
    from .evals.opeval.season import load_rows

    out = _resolve_season(season).parent
    season_json = out / "season.json"
    if not season_json.is_file():
        typer.echo(f"season.json이 없습니다: {season_json} — 먼저 `cg opeval run`", err=True)
        raise typer.Exit(code=1)
    try:
        parent = resolve_bundle(agents_root, bundle, candidate)
    except BundleError as exc:
        typer.echo(f"번들을 열 수 없습니다: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    evolution = evolve(
        parent,
        runs_root=DEFAULT_OPEVAL_RUNS,
        out_dir=out,
        rows=load_rows(season_json),
        # `--apply 0`은 제안만 남긴다 — 후보 세대를 만들지 않는다(문서와 같은 동작).
        candidates=apply_count,
    )
    if as_json:
        typer.echo(json.dumps(evolution.as_dict(), ensure_ascii=False, indent=2))
        return
    typer.echo(
        f"진단 {evolution.bundle_id} g{evolution.generation:03d} · 대표 {evolution.representative}"
    )
    for summary in evolution.reflections:
        detected = summary.get("detected")
        typer.echo(
            f"  {summary.get('match_id')} 분류 {detected} 제안 {summary.get('proposals')} "
            f"{'← 대표' if summary.get('representative') else ''}"
        )
    typer.echo(f"  proposals.jsonl {evolution.proposals_path} ({len(evolution.proposals)}건)")
    if apply_count > 0:
        for build in evolution.candidates:
            typer.echo(
                f"  후보 {build.bundle.generation_name} 적용 {len(build.applied)} "
                f"거부 {len(build.rejected)} → {build.path}"
            )
            for proposal_id, reason in build.rejected:
                typer.echo(f"    ! {proposal_id} {reason}")
    else:
        typer.echo("  적용하지 않았다 — `--apply 1`로 후보 세대를 만든다.")


@opeval_app.command("credit")
def opeval_credit(
    run: Annotated[Path, typer.Argument(help="runs/{match_id} 경로")],
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """결정 신용 재계산·저장본 대조(`cg replay credit`과 같은 검사, §9.6)."""
    recheck = recompute_credit(_open_run(run))
    if as_json:
        typer.echo(json.dumps(recheck.as_dict(), ensure_ascii=False, indent=2))
    else:
        typer.echo(f"{'OK' if recheck.ok else 'MISMATCH'}  {recheck.reason}")
        for side, count in sorted(recheck.rows.items()):
            diff = recheck.mismatched.get(side)
            typer.echo(f"  {side}  rows {count}  {'match' if diff is None else diff}")
    if not recheck.ok:
        raise typer.Exit(code=1)


@opeval_app.command("gate")
def opeval_gate(
    season: Annotated[str, typer.Option("--season", help="시즌 파일 또는 시즌 id")],
    bundle: Annotated[str, typer.Option("--bundle", help="번들 id")],
    candidate: Annotated[str, typer.Option("--candidate", help="후보 세대 이름")],
    baseline_cost_usd_micro: Annotated[
        int | None, typer.Option("--baseline-cost-micro", help="G-4 기준선(교전당 µUSD)")
    ] = None,
    agents_root: Annotated[Path, typer.Option("--agents-root")] = DEFAULT_AGENTS_ROOT,
    runs_root: Annotated[Path, typer.Option("--runs-root")] = DEFAULT_OPEVAL_RUNS,
    allow_real: Annotated[bool, typer.Option("--allow-real")] = False,
    max_usd: Annotated[float | None, typer.Option("--max-usd")] = None,
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """후보 세대를 시즌에 넣어 G-1~G-13으로 판정하고 `gate.json`을 쓴다(머지·승격은 사람 몫)."""
    from .evals.opeval import archive
    from .evals.opeval.bundle import BundleError
    from .evals.opeval.gate import early_elimination, evaluate
    from .evals.opeval.season import SeasonError, SeasonSpec

    path = _resolve_season(season)
    out = path.parent
    try:
        spec = SeasonSpec.from_toml(path)
        runner = _season_runner(
            spec,
            agents_root=agents_root,
            runs_root=runs_root,
            allow_real=allow_real,
            max_usd=max_usd,
        )
        result = runner.run(candidate=candidate, early_stop=early_elimination)
    except (SeasonError, BundleError, RealGateError, ValueError) as exc:
        typer.echo(f"게이트를 시작할 수 없습니다: {exc}", err=True)
        raise typer.Exit(code=2 if isinstance(exc, RealGateError) else 1) from exc
    report = evaluate(
        result,
        bundle=result.entrant,
        baseline_cost_micro=baseline_cost_usd_micro,
    )
    _write_season_artifacts(out, result, report)
    gate_path = report.write(out / "generations" / candidate / "gate.json")
    final_rows = result.rungs[-1].rows if result.rungs else ()
    success = sum(1 for row in final_rows if row.entrant_success)
    entry = archive.entry_for(
        result.entrant,
        report,
        mission_success_rate=(success / len(final_rows) if final_rows else None),
        cost_usd_micro_per_match=(
            sum(row.cost_usd_micro for row in final_rows) // len(final_rows) if final_rows else None
        ),
    )
    archive.record(out / "generations" / candidate, [entry])
    if as_json:
        typer.echo(report.json())
        return
    typer.echo("\n".join(report.table_lines()))
    typer.echo("")
    typer.echo(f"승격 가능: {'예' if report.promotable else '아니오'}")
    if report.flags:
        typer.echo(f"  플래그(탈락 아님): {', '.join(report.flags)}")
    typer.echo(f"  gate.json {gate_path}")
    typer.echo("  승격은 사람이 한다: `cg opeval promote --bundle ... --candidate ...`")


@opeval_app.command("promote")
def opeval_promote(
    bundle: Annotated[str, typer.Option("--bundle", help="번들 id")],
    candidate: Annotated[str, typer.Option("--candidate", help="승격할 후보 세대")],
    gate_file: Annotated[
        Path | None, typer.Option("--gate", help="gate.json 경로(기본은 시즌 디렉터리에서 찾는다)")
    ] = None,
    agents_root: Annotated[Path, typer.Option("--agents-root")] = DEFAULT_AGENTS_ROOT,
    seasons_root: Annotated[Path, typer.Option("--seasons-root")] = DEFAULT_SEASONS_ROOT,
) -> None:
    """게이트를 통과한 후보로 포인터를 교체한다(사람 승인, SD-6)."""
    from .evals.opeval import archive
    from .evals.opeval.gate import load_verdict

    path = gate_file or _gate_path_for(candidate, seasons_root=seasons_root)
    if path is None:
        typer.echo(
            f"{candidate}의 gate.json을 찾지 못했습니다 — `cg opeval gate`를 먼저 돌리거나 "
            "`--gate`로 지정하세요.",
            err=True,
        )
        raise typer.Exit(code=1)
    try:
        verdict = load_verdict(path)
        gate_path = Path(path).resolve()
        if gate_path.parent.parent.name != "generations":
            raise ValueError(
                f"gate.json must be under <season>/generations/<candidate>/: {gate_path}"
            )
        move = archive.promote(
            agents_root, bundle, candidate, verdict, season_dir=gate_path.parents[2]
        )
    except (archive.ArchiveError, FileNotFoundError, ValueError) as exc:
        typer.echo(f"승격하지 않았습니다: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"승격 {move.to_generation} ← {move.from_generation} ({verdict.provider_mode})")
    typer.echo(f"  pointer {move.pointer_path}")
    typer.echo(f"  releases {move.releases_path}")


@opeval_app.command("rollback")
def opeval_rollback(
    bundle: Annotated[str, typer.Option("--bundle", help="번들 id")],
    to: Annotated[str, typer.Option("--to", help="되돌릴 세대(g003)")],
    agents_root: Annotated[Path, typer.Option("--agents-root")] = DEFAULT_AGENTS_ROOT,
) -> None:
    """포인터만 되돌린다 — 교전·비용·결과는 되돌아가지 않는다(§10.7)."""
    from .evals.opeval import archive

    try:
        move = archive.rollback(agents_root, bundle, to=to)
    except (archive.ArchiveError, FileNotFoundError, ValueError) as exc:
        typer.echo(f"롤백하지 않았습니다: {exc}", err=True)
        raise typer.Exit(code=1) from exc
    typer.echo(f"롤백 {move.to_generation} ← {move.from_generation}")
    typer.echo(f"  pointer {move.pointer_path}")
