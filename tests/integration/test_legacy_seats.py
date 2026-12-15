"""통합: 레거시 3좌석 대조군 — P4-2 이전과 **같은 해시·같은 호출 수** (설계 §4.7, C-10)."""

from __future__ import annotations

import json
from pathlib import Path

from typer.testing import CliRunner

from commandgrid.cli import app
from commandgrid.harness.replay import verify_replay
from commandgrid.harness.runner import MatchConfig, MatchRunner
from commandgrid.harness.seat import scheduled_calls

runner = CliRunner()

#: P4-2 **이전**(`main` = 503d526)에서 측정한 값. 레거시 모드는 이 값을 한 비트도 바꾸지 않아야
#: 한다 — 그래야 좌석 통합이 성과를 깎았는지를 같은 코드로 비교할 수 있다(§4.7).
PRE_P4_2 = {
    "east-600": {
        "config": {
            "scenario": "sc-east-coast-01",
            "seed": 7,
            "time_limit_ticks": 600,
            "beachhead_ticks": 300,
        },
        "ticks": 600,
        "state_hash": "87a1bf789075b4e83f4e0737",
        "winner": "RED",
        "decisions_ok": 72,
        "accepted": 326,
        "calls_per_side": 36,
    },
    "ridge-600": {
        "config": {
            "scenario": "sc-ridge-defense-01",
            "seed": 11,
            "time_limit_ticks": 600,
            "beachhead_ticks": 300,
        },
        "ticks": 600,
        "state_hash": "f7e83a69f154a90235a10b47",
        "winner": "BLUE",
        "decisions_ok": 72,
        "accepted": 325,
        "calls_per_side": 36,
    },
    "east-27000": {
        "config": {"scenario": "sc-east-coast-01", "seed": 7, "time_limit_ticks": 27_000},
        "ticks": 4_292,
        "state_hash": "0734a634bcacddc688937160",
        "winner": "BLUE",
        "decisions_ok": 518,
        "accepted": 1_559,
        "calls_per_side": 259,
    },
}


def _run(case: str, *, record: bool = False, **overrides: object) -> MatchRunner:
    data = PRE_P4_2[case]["config"]
    config = MatchConfig(
        record=record,
        speed=0,
        seat_mode="legacy",
        **data,  # type: ignore[arg-type]
        **overrides,  # type: ignore[arg-type]
    )
    match = MatchRunner(config)
    match.run()
    return match


def test_legacy_mode_reproduces_pre_p4_2_hashes() -> None:
    for case, expected in PRE_P4_2.items():
        match = _run(case)
        result = match.finish()
        metrics = match.metrics()
        assert result.ticks == expected["ticks"], case
        assert result.state_hash == expected["state_hash"], case
        assert result.winner == expected["winner"], case
        assert metrics["decisions"].get("OK") == expected["decisions_ok"], case
        assert metrics["orders"]["accepted"] == expected["accepted"], case
        assert metrics["seats"]["calls"] == {
            "BLUE": expected["calls_per_side"],
            "RED": expected["calls_per_side"],
        }, case
        assert metrics["fallback"]["decisions"] == 0, case


def test_legacy_manifest_keeps_three_seats(tmp_path: Path) -> None:
    match = _run("east-600", record=True)
    store = match.artifacts
    assert store is not None
    manifest = store.read_json("manifest.json")
    assert manifest["seat_mode"] == "legacy"
    seats = [(agent["side"], agent["seat_id"], agent["role"]) for agent in manifest["agents"]]
    assert seats == [
        ("BLUE", "BLUE:BATTALION", "BATTALION"),
        ("BLUE", "BLUE:COMMANDER", "COMMANDER"),
        ("BLUE", "BLUE:SORTIE", "SORTIE"),
        ("RED", "RED:BATTALION", "BATTALION"),
        ("RED", "RED:COMMANDER", "COMMANDER"),
        ("RED", "RED:SORTIE", "SORTIE"),
    ]
    cadences = {agent["seat_id"]: agent["cadence_ticks"] for agent in manifest["agents"]}
    assert cadences["BLUE:COMMANDER"] == 150
    assert cadences["BLUE:BATTALION"] == 30
    assert cadences["BLUE:SORTIE"] == 50
    # 레거시 좌석은 좌석 스펙을 덮어쓰지 않는다(역할 기본값 그대로) — 폴백도 켜지 않는다.
    for agent in manifest["agents"]:
        assert agent["seat_spec"] == {
            "formation_id": agent["seat_spec"]["formation_id"],
            "allowed_orders": None,
            "max_orders": None,
            "valid_ticks": None,
        }
        assert agent["fallback_seat"] is False
    assert verify_replay(store).ok


def test_legacy_calls_are_the_design_table_numbers() -> None:
    """45분 1,620회 / 10분 360회(설계 §4.9 레거시 행) — 좌석별 cadence의 합이다."""
    runner = MatchRunner(MatchConfig(record=False, speed=0, seat_mode="legacy"))
    seats = {slot.role: slot for slot in runner._scheduler.slots if slot.side == "RED"}
    assert scheduled_calls(27_000, seats["COMMANDER"].cadence_ticks) == 180
    assert scheduled_calls(27_000, seats["BATTALION"].cadence_ticks) == 900
    assert scheduled_calls(27_000, seats["SORTIE"].cadence_ticks) == 540
    assert sum(scheduled_calls(27_000, slot.cadence_ticks) for slot in seats.values()) == 1_620
    assert sum(scheduled_calls(6_000, slot.cadence_ticks) for slot in seats.values()) == 360


def test_cli_seat_mode_flag_selects_the_legacy_contrast(tmp_path: Path) -> None:
    config = tmp_path / "match.toml"
    config.write_text(
        '[match]\nscenario = "sc-east-coast-01"\nseed = 7\nrecord = true\nspeed = 0\n',
        encoding="utf-8",
    )
    default = runner.invoke(app, ["match", "new", "-c", str(config)])
    assert default.exit_code == 0, default.output
    assert "seat_mode           c2" in default.output
    assert "BLUE:TOC-C2" in default.output

    legacy = runner.invoke(app, ["match", "new", "-c", str(config), "--seat-mode", "legacy"])
    assert legacy.exit_code == 0, legacy.output
    assert "seat_mode           legacy" in legacy.output
    assert "BLUE:COMMANDER" in legacy.output
    assert "BLUE:BATTALION" in legacy.output
    assert "BLUE:SORTIE" in legacy.output

    run = runner.invoke(
        app,
        [
            "match",
            "run",
            "-c",
            str(config),
            "--seat-mode",
            "legacy",
            "--ticks",
            "120",
            "--runs-dir",
            str(tmp_path / "runs"),
            "--json",
        ],
    )
    assert run.exit_code == 0, run.output
    payload = json.loads(run.output)
    manifest = json.loads((tmp_path / "runs" / payload["match_id"] / "manifest.json").read_text())
    assert manifest["seat_mode"] == "legacy"
    assert len(manifest["agents"]) == 6


def test_cli_rejects_an_unknown_seat_mode(tmp_path: Path) -> None:
    config = tmp_path / "match.toml"
    config.write_text('[match]\nscenario = "sc-east-coast-01"\n', encoding="utf-8")
    result = runner.invoke(app, ["match", "new", "-c", str(config), "--seat-mode", "three"])
    assert result.exit_code != 0
