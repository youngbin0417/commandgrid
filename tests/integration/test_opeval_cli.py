"""통합: `cg opeval` CLI — 시즌 실행·평가표·진단·게이트·승격 거부·롤백 (설계 §11.5, P4-8).

CLI는 파일 계약(`season.json`·`table.json`·`gate.json`·`pointer.json`)으로만 확인한다.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from commandgrid.cli import app
from commandgrid.evals.opeval.bundle import load_bundle
from commandgrid.evals.opeval.gate import GateReport
from commandgrid.evals.opeval.season import (
    SeasonResult,
    SeasonSpec,
    stored_result_hashes,
    write_result,
)

runner = CliRunner()

SEASON = """
[season]
id = "cli-s"
scenario = "sc-east-coast-01"
seeds = "7"
holdout = "27"
swap = true
ticks = 150
prompt_cap_tokens = 2200
cadence_ticks = 50
provider_mode = "fixture"

[[entrant]]
bundle = "blue-anvil"
side = "BLUE"

[[anchor]]
bundle = "anchor-rulebot-strong"
side = "RED"
id = "anchor-rulebot-strong"

[gate]
rungs = [1]
"""


@pytest.fixture(autouse=True)
def clean_gate_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CG_ALLOW_REAL", raising=False)
    monkeypatch.delenv("CG_MAX_USD", raising=False)


@pytest.fixture
def workspace(tmp_path: Path) -> dict[str, Path]:
    # 커밋된 g000만 옮긴다 — 후보·포인터 같은 실행 산출물은 테스트가 스스로 만든다.
    agents = tmp_path / "opeval" / "agents"
    for bundle in ("blue-anvil", "anchor-rulebot-strong"):
        target = agents / bundle / "generations" / "g000"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(Path("opeval/agents") / bundle / "generations" / "g000", target)
    seasons = tmp_path / "opeval" / "seasons"
    for scenario in ("sc-east-coast-01", "sc-ridge-defense-01"):
        target = tmp_path / "opeval" / "scenarios" / scenario
        target.mkdir(parents=True)
        shutil.copy(Path("opeval/scenarios") / scenario / "moe.toml", target / "moe.toml")
    season = seasons / "cli-s" / "season.toml"
    season.parent.mkdir(parents=True)
    season.write_text(SEASON, encoding="utf-8")
    runs = tmp_path / "runs"
    return {
        "root": tmp_path,
        "agents": agents,
        "seasons": seasons,
        "season": season,
        "runs": runs,
        "moe": tmp_path / "opeval" / "scenarios" / "sc-east-coast-01" / "moe.toml",
    }


def _run(workspace: dict[str, Path], *args: str) -> object:
    # `moe.toml`은 cwd 기준 상대 경로로 찾는다 — 시즌 파일에 명시해 cwd와 무관하게 만든다.
    season = workspace["season"]
    text = season.read_text(encoding="utf-8")
    if "moe_file" not in text:
        text = text.replace(
            'provider_mode = "fixture"',
            f'provider_mode = "fixture"\nmoe_file = "{workspace["moe"]}"',
        )
        season.write_text(text, encoding="utf-8")
    return runner.invoke(app, list(args))


def test_run_gate_and_promote_refusal(workspace: dict[str, Path]) -> None:
    season = str(workspace["season"])
    agents = str(workspace["agents"])
    runs = str(workspace["runs"])

    result = _run(
        workspace,
        "opeval",
        "run",
        "--season",
        season,
        "--agents-root",
        agents,
        "--runs-root",
        runs,
    )
    assert result.exit_code == 0, result.output
    assert "provider_mode fixture" in result.output
    out = workspace["season"].parent
    for name in ("season.json", "table.json", "table.md", "moe.json"):
        assert (out / name).is_file(), name
    table = json.loads((out / "table.json").read_text(encoding="utf-8"))
    assert table["rows"][0]["n"] == 4

    diagnoses = _run(
        workspace,
        "opeval",
        "diagnose",
        "--season",
        season,
        "--bundle",
        "blue-anvil",
        "--apply",
        "1",
        "--agents-root",
        agents,
    )
    assert diagnoses.exit_code == 0, diagnoses.output
    assert (out / "generations" / "g000" / "proposals.jsonl").is_file()
    candidate = workspace["agents"] / "blue-anvil" / "generations" / "g001-cand-1"
    assert candidate.is_dir()

    gate = _run(
        workspace,
        "opeval",
        "gate",
        "--season",
        season,
        "--bundle",
        "blue-anvil",
        "--candidate",
        "g001-cand-1",
        "--agents-root",
        agents,
        "--runs-root",
        runs,
    )
    assert gate.exit_code == 0, gate.output
    gate_path = out / "generations" / "g001-cand-1" / "gate.json"
    payload = json.loads(gate_path.read_text(encoding="utf-8"))
    assert payload["schema"] == "gate-v1"
    assert payload["candidate"] == "g001-cand-1"
    assert set(payload["gates"]) == {
        "G-1",
        "G-2",
        "G-3",
        "G-4",
        "G-5",
        "G-6",
        "G-7",
        "G-8",
        "G-9",
        "G-10",
        "G-11",
        "G-12",
        "G-13",
    }
    assert payload["promotable"] is False
    assert (payload["season_spec_hash"], payload["season_result_hash"]) == (
        stored_result_hashes(out / "season.json")
    )
    assert (out / "generations" / "g001-cand-1" / "archive.json").is_file()

    # 게이트가 막은 후보는 승격되지 않고, 포인터도 생기지 않는다.
    refused = _run(
        workspace,
        "opeval",
        "promote",
        "--bundle",
        "blue-anvil",
        "--candidate",
        "g001-cand-1",
        "--agents-root",
        agents,
        "--seasons-root",
        str(workspace["seasons"]),
    )
    assert refused.exit_code == 1
    assert "승격하지 않았습니다" in refused.output
    assert not (workspace["agents"] / "blue-anvil" / "pointer.json").exists()


def _promotion_fixture(
    workspace: dict[str, Path],
) -> tuple[Path, Path, SeasonResult]:
    """승격 배관 테스트용 후보·`season.json` — 증거는 그 후보·번들·시즌 결과에 묶인다."""
    bundle_dir = workspace["agents"] / "blue-anvil"
    source = bundle_dir / "generations" / "g000"
    candidate = bundle_dir / "generations" / "g001-cand-1"
    candidate.mkdir()
    for name in ("bundle.toml", "playbook.md", "memory.jsonl"):
        text = (source / name).read_text(encoding="utf-8")
        (candidate / name).write_text(text, encoding="utf-8")
    (candidate / "bundle.toml").write_text(
        (source / "bundle.toml")
        .read_text(encoding="utf-8")
        .replace("generation = 0", "generation = 1"),
        encoding="utf-8",
    )
    spec = SeasonSpec.from_toml(workspace["season"])
    result = SeasonResult(spec=spec, entrant=load_bundle(candidate), rungs=(), truncated=False)
    season_dir = workspace["seasons"] / "cli-s"
    write_result(season_dir, result)
    return candidate, season_dir, result


def _write_bound_gate(candidate: Path, season_dir: Path, result: SeasonResult) -> Path:
    spec_hash, result_hash = stored_result_hashes(season_dir / "season.json")
    report = GateReport(
        bundle_id="blue-anvil",
        candidate="g001-cand-1",
        generation=1,
        parent_generation=0,
        season_id=result.spec.id,
        provider_mode="real",
        bundle_hash=load_bundle(candidate).bundle_hash,
        gates=(),
        rungs=(),
        season_spec_hash=spec_hash,
        season_result_hash=result_hash,
    )
    return report.write(season_dir / "generations" / "g001-cand-1" / "gate.json")


def test_promote_and_rollback_through_the_cli(workspace: dict[str, Path]) -> None:
    agents = workspace["agents"]
    seasons = workspace["seasons"]
    bundle_dir = agents / "blue-anvil"
    candidate, season_dir, result = _promotion_fixture(workspace)
    # 이 테스트는 승격 배관(포인터·릴리스·롤백)만 본다. 증거는 실제 리포트 모양으로 만들되,
    # 증거가 **그 후보의 그 번들·그 시즌 결과**에 묶여 있어야 한다는 계약(#27, #38)은 그대로 지킨다.
    _write_bound_gate(candidate, season_dir, result)
    promoted = _run(
        workspace,
        "opeval",
        "promote",
        "--bundle",
        "blue-anvil",
        "--candidate",
        "g001-cand-1",
        "--agents-root",
        str(agents),
        "--seasons-root",
        str(seasons),
    )
    assert promoted.exit_code == 0, promoted.output
    pointer = json.loads((bundle_dir / "pointer.json").read_text(encoding="utf-8"))
    assert pointer["generation_name"] == "g001-cand-1"
    assert (bundle_dir / "releases.md").is_file()

    rolled = _run(
        workspace,
        "opeval",
        "rollback",
        "--bundle",
        "blue-anvil",
        "--to",
        "g000",
        "--agents-root",
        str(agents),
    )
    assert rolled.exit_code == 0, rolled.output
    pointer = json.loads((bundle_dir / "pointer.json").read_text(encoding="utf-8"))
    assert pointer["generation_name"] == "g000"
    assert [entry["action"] for entry in pointer["history"]] == ["promote", "rollback"]


def test_promote_cli_refuses_stale_or_tampered_evidence_without_traceback(
    workspace: dict[str, Path],
) -> None:
    """시즌 재실행으로 `season.json`이 바뀌거나 `gate.json`이 편집되면 깔끔하게 거부한다(#38)."""
    agents = workspace["agents"]
    candidate, season_dir, result = _promotion_fixture(workspace)
    gate_path = _write_bound_gate(candidate, season_dir, result)
    pointer_path = workspace["agents"] / "blue-anvil" / "pointer.json"

    def attempt() -> Any:
        return _run(
            workspace,
            "opeval",
            "promote",
            "--bundle",
            "blue-anvil",
            "--candidate",
            "g001-cand-1",
            "--agents-root",
            str(agents),
            "--seasons-root",
            str(workspace["seasons"]),
        )

    rerun = replace(result, spec=replace(result.spec, seeds=(11, 12)))
    write_result(season_dir, rerun)
    stale = attempt()
    assert stale.exit_code == 1
    assert "승격하지 않았습니다" in stale.output
    assert "Traceback" not in stale.output
    assert not pointer_path.exists()

    write_result(season_dir, result)
    edited = json.loads(gate_path.read_text(encoding="utf-8"))
    edited["season_result_hash"] = "0" * 64
    gate_path.write_text(json.dumps(edited, ensure_ascii=False), encoding="utf-8")
    tampered = attempt()
    assert tampered.exit_code == 1
    assert "승격하지 않았습니다" in tampered.output
    assert "Traceback" not in tampered.output
    assert not pointer_path.exists()


def test_season_missing_and_real_gate(workspace: dict[str, Path]) -> None:
    missing = _run(
        workspace,
        "opeval",
        "run",
        "--season",
        "no-such-season",
        "--agents-root",
        str(workspace["agents"]),
    )
    assert missing.exit_code != 0

    real = workspace["season"]
    real.write_text(
        real.read_text(encoding="utf-8").replace(
            'provider_mode = "fixture"', 'provider_mode = "real"'
        ),
        encoding="utf-8",
    )
    blocked = _run(
        workspace,
        "opeval",
        "run",
        "--season",
        str(real),
        "--agents-root",
        str(workspace["agents"]),
        "--runs-root",
        str(workspace["runs"]),
    )
    assert blocked.exit_code == 2
    assert "CG_ALLOW_REAL" in blocked.output
