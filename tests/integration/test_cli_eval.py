"""통합: `cg eval` CLI — 스위트 실행·리포트 경로·실측 게이트 종료 코드 (SPEC §9)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from commandgrid.cli import app

runner = CliRunner()

MATRIX = """
[suite]
id = "cli-smoke"
seeds = "7"
ticks = 120
beachhead_ticks = 60
swap = false
record = false
speed = 0
evidence = "T0"

[[matchup]]
name = "rb-vs-rb"
blue = "rulebot"
red = "rulebot"
"""


@pytest.fixture(autouse=True)
def clean_gate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CG_ALLOW_REAL", raising=False)
    monkeypatch.delenv("CG_MAX_USD", raising=False)


def test_eval_run_writes_report(tmp_path: Path) -> None:
    matrix = tmp_path / "smoke.toml"
    matrix.write_text(MATRIX, encoding="utf-8")
    result = runner.invoke(
        app,
        [
            "eval",
            "run",
            "--matrix",
            str(matrix),
            "--out",
            str(tmp_path / "out"),
            "--runs-dir",
            str(tmp_path / "runs"),
        ],
    )
    assert result.exit_code == 0, result.output
    assert "suite cli-smoke" in result.output
    assert "[T0]" in result.output
    assert "rb-vs-rb" in result.output
    payload = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert payload["meta"]["suite_id"] == "cli-smoke"
    assert payload["matchups"][0]["n"] == 1
    assert (tmp_path / "out" / "report.md").is_file()


def test_eval_run_json_output(tmp_path: Path) -> None:
    matrix = tmp_path / "smoke.toml"
    matrix.write_text(MATRIX, encoding="utf-8")
    result = runner.invoke(
        app,
        [
            "eval",
            "run",
            "--matrix",
            str(matrix),
            "--out",
            str(tmp_path / "out"),
            "--runs-dir",
            str(tmp_path / "runs"),
            "--json",
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert payload["meta"]["evidence"] == "T0"


def test_eval_run_blocks_real_llm_without_gate(tmp_path: Path) -> None:
    """플래그도 상한도 없이 실 모델을 부르려 하면 매치를 한 판도 돌리기 전에 멈춘다."""
    result = runner.invoke(
        app,
        [
            "eval",
            "compare",
            "--a",
            "llm:model-a",
            "--b",
            "rulebot",
            "--seeds",
            "7",
            "--ticks",
            "20",
            "--max-usd",
            "0.01",
            "--out",
            str(tmp_path / "out"),
            "--runs-dir",
            str(tmp_path / "runs"),
        ],
    )
    assert result.exit_code == 2
    assert "CG_ALLOW_REAL" in result.output
    assert not (tmp_path / "out" / "report.json").exists()


def test_eval_run_requires_cap_even_with_flag(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "eval",
            "compare",
            "--a",
            "llm:model-a",
            "--b",
            "rulebot",
            "--ticks",
            "20",
            "--allow-real",
            "--out",
            str(tmp_path / "out"),
            "--runs-dir",
            str(tmp_path / "runs"),
        ],
    )
    assert result.exit_code == 2
    assert "CG_MAX_USD" in result.output


def test_eval_compare_rulebot_runs_both_seats(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "eval",
            "compare",
            "--a",
            "rulebot",
            "--b",
            "rulebot",
            "--seeds",
            "7",
            "--ticks",
            "120",
            "--beachhead-ticks",
            "60",
            "--out",
            str(tmp_path / "out"),
            "--runs-dir",
            str(tmp_path / "runs"),
        ],
    )
    assert result.exit_code == 0, result.output
    payload = json.loads((tmp_path / "out" / "report.json").read_text(encoding="utf-8"))
    assert payload["matchups"][0]["n"] == 2  # 진영 스왑 기본 켜짐
    assert payload["matchups"][0]["self_play"] is True


def test_bad_selector_is_a_config_error(tmp_path: Path) -> None:
    result = runner.invoke(
        app,
        [
            "eval",
            "compare",
            "--a",
            "vendor:model-x",
            "--b",
            "rulebot",
            "--out",
            str(tmp_path / "out"),
        ],
    )
    assert result.exit_code == 1
    assert "selector" in result.output
