"""단위: 시즌 실행·사다리·결정적 재현·진화 — 설계 §11.1·§11.4·§10.1 (P4-8).

이 파일이 `fixture 시즌 1회전 결정적 재현`의 증거다: 같은 입력을 두 번 돌리면 `gate.json`·
`moe.json`·`table.json`이 **바이트로 같다**.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from commandgrid.core.ids import TICK_MS
from commandgrid.evals.gate import RealGate, SuiteBudget
from commandgrid.evals.opeval.evolver import evolve
from commandgrid.evals.opeval.gate import (
    early_elimination,
    evaluate,
    g3_validity,
    g4_cost,
    g8_prompt_cap,
)
from commandgrid.evals.opeval.moe import MoeValues
from commandgrid.evals.opeval.season import (
    EngagementRow,
    Participant,
    SeasonError,
    SeasonRunner,
    SeasonSpec,
    _match_id,
    credit_mean,
    decision_counts,
    entrant_accounting,
    load_rows,
    write_result,
)
from commandgrid.evals.opeval.table import build_table, write_moe, write_table
from commandgrid.harness.artifacts import MATCH_ID_PATTERN
from commandgrid.harness.runner import MatchRunner

COMMITTED = "opeval/seasons/fixture-s/season.toml"

TINY_SEASON = """
[season]
id = "t-s"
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


def write_season(tmp_path: Path, text: str = TINY_SEASON) -> Path:
    path = tmp_path / "seasons" / "t-s" / "season.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_committed_fixture_season_parses() -> None:
    spec = SeasonSpec.from_toml(COMMITTED)
    assert spec.id == "fixture-s"
    assert spec.provider_mode == "fixture"
    assert spec.seeds == (7, 8)
    assert spec.holdout == (27, 28)
    assert spec.rungs == (2,)
    assert spec.fixture_ladder is True
    assert [anchor.label for anchor in spec.anchors] == ["anchor-rulebot-strong"]
    payload = spec.as_dict()
    assert payload["entrant"] == {"bundle": "blue-anvil", "side": "BLUE"}


def test_planned_season_parses() -> None:
    spec = SeasonSpec.from_toml("opeval/seasons/s-2026-12-a/season.toml")
    assert spec.rungs == (5, 15)
    assert spec.max_usd == 10.0
    assert spec.ticks == 6_000


REAL_SEASON = TINY_SEASON.replace('provider_mode = "fixture"', 'provider_mode = "real"')
REAL_BUDGET = """
[budget]
price_usd_micro_per_1k_in = 270
price_usd_micro_per_1k_out = 1100
price_usd_micro_per_1k_in_cached = 70
max_calls_per_side = 40
"""


def test_real_season_defaults_to_a_tick_length_pacing(tmp_path: Path) -> None:
    """실측 시즌은 페이싱이 `TICK_MS`여야 데드라인이 벽시계에 존재한다(§3.6).

    fixture는 가속 모드라 페이싱이 쓰이지 않는다 — 기본 1ms는 실측에 쓰이면 모든 호출을 늦춘다.
    """
    spec = SeasonSpec.from_toml(write_season(tmp_path, REAL_SEASON))
    assert spec.provider_mode == "real"
    assert spec.speed == 1.0
    assert spec.pacing_ms == TICK_MS
    assert SeasonSpec.from_toml(write_season(tmp_path)).pacing_ms == 1
    paced_text = REAL_SEASON.replace(
        'provider_mode = "real"', f'provider_mode = "real"\npacing_ms = {TICK_MS}'
    )
    paced = SeasonSpec.from_toml(write_season(tmp_path, paced_text))
    assert paced.pacing_ms == TICK_MS
    for bad in (0, 1, 99, 250):
        with pytest.raises(SeasonError):
            SeasonSpec.from_toml(
                write_season(
                    tmp_path,
                    REAL_SEASON.replace(
                        'provider_mode = "real"',
                        f'provider_mode = "real"\npacing_ms = {bad}',
                    ),
                )
            )


def test_cadence_ticks_reaches_the_match_and_agents(tmp_path: Path) -> None:
    """`season.toml`의 `cadence_ticks`는 양 진영 C2 좌석에 적용된다(#35)."""
    text = TINY_SEASON.replace("cadence_ticks = 50", "cadence_ticks = 30")
    spec = SeasonSpec.from_toml(write_season(tmp_path, text))
    assert spec.cadence_ticks == 30
    runner = SeasonRunner(spec, runs_root=tmp_path / "runs")
    config = runner.config_for(match_id="m-t-s-01", seed=7, entrant_side="BLUE", anchor_side="RED")
    assert config.sides["BLUE"].commander.cadence_ticks == 30
    assert config.sides["RED"].commander.cadence_ticks == 30
    match = MatchRunner(config, world=config.to_world(), artifacts_root=tmp_path / "mrun")
    match.run()
    seats = match.metrics()["seats"]["agents"]
    assert {agent["cadence_ticks"] for agent in seats} == {30}
    # 기본값 50은 번들 좌석과 같고, 실제 교전에서도 그 값으로 기록된다.
    default_spec = SeasonSpec.from_toml(write_season(tmp_path))
    default_config = SeasonRunner(default_spec, runs_root=tmp_path / "runs").config_for(
        match_id="m-t-s-02", seed=7, entrant_side="BLUE", anchor_side="RED"
    )
    assert default_config.sides["BLUE"].commander.cadence_ticks == 50
    with pytest.raises(SeasonError):
        SeasonSpec.from_toml(
            write_season(tmp_path, TINY_SEASON.replace("cadence_ticks = 50", "cadence_ticks = 0"))
        )


def test_real_season_budget_block_is_strict(tmp_path: Path) -> None:
    """`[budget]`은 단가표를 교전 예산으로 넘긴다 — 모르는 키는 거부하고 단가 없는 실측은 막는다."""
    spec = SeasonSpec.from_toml(write_season(tmp_path, REAL_SEASON + REAL_BUDGET))
    assert spec.prices_configured is True
    budget = spec.budget_spec()
    assert budget.price().cost_micro(tokens_in=1_000, tokens_out=0) == 270
    assert budget.price().cost_micro(tokens_in=1_000, tokens_out=0, cached_tokens_in=1_000) == 70
    assert budget.max_calls_per_side == 40
    assert SeasonSpec.from_toml(write_season(tmp_path, REAL_SEASON)).prices_configured is False
    with pytest.raises(SeasonError):
        SeasonSpec.from_toml(
            write_season(
                tmp_path,
                REAL_SEASON + "\n[budget]\nprice_usd_micro_per_1k_in = 1\nnonsense = 2\n",
            )
        )


def test_real_season_refuses_to_start_without_a_price_card(tmp_path: Path) -> None:
    """게이트를 통과해도 단가표가 없으면 시작하지 않는다 — 0원짜리 실측은 비용을 주장할 수 없다."""
    spec = SeasonSpec.from_toml(write_season(tmp_path, REAL_SEASON))
    runner = SeasonRunner(
        spec,
        runs_root=tmp_path / "runs",
        gate=RealGate.resolve(allow_real=True, max_usd=1.0),
        env={},
    )
    with pytest.raises(SeasonError) as caught:
        runner.run()
    assert "price card" in str(caught.value)


@pytest.mark.parametrize(
    ("text", "message"),
    [
        (TINY_SEASON.replace('seeds = "7"', 'seeds = "7-8"'), None),
        ("[season]\nid='x'\n", "entrant"),
    ],
)
def test_season_spec_errors(tmp_path: Path, text: str, message: str | None) -> None:
    if message is None:
        spec = SeasonSpec.from_toml(write_season(tmp_path, text))
        assert spec.seeds == (7, 8)
        return
    with pytest.raises(SeasonError):
        SeasonSpec.from_toml(write_season(tmp_path, text))


def test_season_spec_rejects_bad_values(tmp_path: Path) -> None:
    with pytest.raises(SeasonError):
        SeasonSpec.from_toml(
            write_season(tmp_path, TINY_SEASON.replace("rungs = [1]", "rungs = [3, 2]"))
        )
    with pytest.raises(SeasonError):
        SeasonSpec.from_toml(
            write_season(
                tmp_path,
                TINY_SEASON.replace("prompt_cap_tokens = 2200", "prompt_cap_tokens = 4200"),
            )
        )
    with pytest.raises(SeasonError):
        SeasonSpec.from_toml(
            write_season(tmp_path, TINY_SEASON.replace('side = "RED"', 'side = "GREEN"'))
        )
    runner = SeasonRunner(SeasonSpec.from_toml(write_season(tmp_path)))
    with pytest.raises(SeasonError):
        runner.spec.seeds_for("holdout", 3)


def test_run_pair_swaps_sides(tmp_path: Path) -> None:
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    runner = SeasonRunner(spec, runs_root=tmp_path / "runs")
    pair = runner.run_pair(seed=7, seed_set="evol", rung=1, tag="r1")
    assert len(pair) == 2
    assert {row.entrant_side for row in pair} == {"BLUE", "RED"}
    assert [row.anchor_side for row in pair] == ["RED", "BLUE"]
    assert pair[0].match_id != pair[1].match_id
    assert all(row.match_id.startswith("m-t-s-") for row in pair)
    assert all(row.entrant == "blue-anvil" for row in pair)
    assert all(row.approval_enabled is False for row in pair)
    # 룰봇끼리의 fixture 교전은 비용이 0이다(모델 호출 없음).
    assert all(row.cost_usd_micro == 0 for row in pair)


def test_run_rung_is_deterministic(tmp_path: Path) -> None:
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    first = SeasonRunner(spec, runs_root=tmp_path / "runs-a").run_rung(1, 1)
    second = SeasonRunner(spec, runs_root=tmp_path / "runs-b").run_rung(1, 1)
    assert [row.as_dict() for row in first.rows] == [row.as_dict() for row in second.rows]
    assert first.stats("evol").n == 2
    assert first.stats("holdout").n == 2


def test_run_rung_stops_when_the_budget_is_gone(tmp_path: Path) -> None:
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    budget = SuiteBudget(1)
    budget.charge(2)
    result = SeasonRunner(spec, runs_root=tmp_path / "runs").run_rung(1, 1, budget=budget)
    assert result.stopped_by_budget is True
    assert result.rows == ()


def test_fixture_season_reproduces_gate_and_moe(tmp_path: Path) -> None:
    """fixture 시즌 1회전 결정적 재현 — gate.json·moe.json·table.json이 바이트로 같다."""
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    outputs: list[dict[str, bytes]] = []
    for label in ("a", "b"):
        out = tmp_path / label
        result = SeasonRunner(spec, runs_root=tmp_path / f"runs-{label}").run(
            early_stop=early_elimination
        )
        report = evaluate(result, bundle=result.entrant)
        write_result(out, result)
        write_table(out, build_table(result, report))
        write_moe(out, result)
        report.write(out / "generations" / result.entrant.generation_name / "gate.json")
        outputs.append(
            {
                name: (out / name).read_bytes()
                for name in ("season.json", "table.json", "table.md", "moe.json")
            }
        )
        gate_path = out / "generations" / result.entrant.generation_name / "gate.json"
        gate_bytes = gate_path.read_bytes()
        outputs[-1]["gate.json"] = gate_bytes
    assert outputs[0] == outputs[1]

    gate = json.loads(outputs[0]["gate.json"])
    assert gate["schema"] == "gate-v1"
    assert gate["provider_mode"] == "fixture"
    assert gate["sample"]["n"] == 1
    assert gate["sample"]["engagements"] == 4
    # 계약 사다리를 낮춘 시즌은 승격할 수 없다(G-6).
    assert "G-6" in gate["summary"]["failed"]
    assert gate["promotable"] is False
    table = json.loads(outputs[0]["table.json"])
    assert table["evidence"] == "T0"
    assert table["rows"][0]["participant"] == "blue-anvil"
    assert table["rows"][0]["n"] == 4
    moe = json.loads(outputs[0]["moe.json"])
    assert len(moe["rows"]) == 4
    assert moe["aggregate"]["entrant"]["n"] == 4


def test_season_pins_the_anchor_hash_and_records_it(tmp_path: Path) -> None:
    """앵커는 라벨이 아니라 바이트로 동결된다 — 핀과 교전 기록이 같은 해시여야 한다(#30)."""
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    runner = SeasonRunner(spec, runs_root=tmp_path / "runs")
    pins = runner.anchor_pins()
    assert set(pins) == {"anchor-rulebot-strong"}
    assert all(pins.values())
    pair = runner.run_pair(seed=7, seed_set="evol", rung=1, tag="r1")
    assert all(row.anchor_bundle_hash == pins["anchor-rulebot-strong"] for row in pair)
    assert all(row.entrant_bundle_hash for row in pair)
    result = runner.run()
    payload = json.loads(write_result(tmp_path / "out", result).read_text(encoding="utf-8"))
    assert payload["anchor_pins"] == pins
    pinned = pins["anchor-rulebot-strong"]
    assert all(row["anchor_bundle_hash"] == pinned for row in payload["rows"])


def test_season_refuses_an_unpinned_anchor(tmp_path: Path) -> None:
    """시즌이 핀하지 않은 앵커와는 교전하지 않는다 — 기준선은 시즌이 정한다(#30)."""
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    runner = SeasonRunner(spec, runs_root=tmp_path / "runs")
    stray = Participant(bundle="anchor-rulebot-strong", side="RED", anchor_id="stray-anchor")
    with pytest.raises(SeasonError, match="not pinned"):
        runner.run_pair(seed=7, seed_set="evol", rung=1, tag="r1", anchor=stray)


def test_season_refuses_an_anchor_that_changed_mid_season(tmp_path: Path) -> None:
    """시즌 도중 앵커 번들 바이트가 바뀌면 교전을 기록하지 않는다(#30)."""
    agents = tmp_path / "agents"
    shutil.copytree("opeval/agents", agents)
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    runner = SeasonRunner(spec, agents_root=agents, runs_root=tmp_path / "runs")
    pinned = runner.anchor_pins()["anchor-rulebot-strong"]
    playbook = agents / "anchor-rulebot-strong" / "generations" / "g000" / "playbook.md"
    playbook.write_text(playbook.read_text(encoding="utf-8") + "\n## INTENT\nhold the line\n")
    runner._bundles.clear()
    with pytest.raises(SeasonError, match="changed mid-season"):
        runner.run_pair(seed=7, seed_set="evol", rung=1, tag="r1")
    assert pinned != runner.bundle("anchor-rulebot-strong").bundle_hash


def test_season_json_round_trips_rows(tmp_path: Path) -> None:
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    result = SeasonRunner(spec, runs_root=tmp_path / "runs").run()
    out = tmp_path / "out"
    path = write_result(out, result)
    rows = load_rows(path)
    assert len(rows) == 4
    assert rows[0].as_dict() == result.rungs[0].rows[0].as_dict()


def test_evolve_builds_a_candidate_from_the_season(tmp_path: Path) -> None:
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    agents = tmp_path / "agents"
    shutil.copytree(Path("opeval/agents/blue-anvil"), agents / "blue-anvil")
    shutil.copytree(Path("opeval/agents/anchor-rulebot-strong"), agents / "anchor-rulebot-strong")
    runner = SeasonRunner(spec, agents_root=agents, runs_root=tmp_path / "runs")
    result = runner.run()
    out = tmp_path / "out"
    write_result(out, result)
    before = sorted(path.name for path in (agents / "blue-anvil" / "generations").iterdir())
    evolution = evolve(
        result.entrant,
        runs_root=tmp_path / "runs",
        out_dir=out,
        rows=result.rungs[0].rows,
    )
    assert evolution.proposals_path.is_file()
    assert evolution.representative
    assert len(evolution.reflections) == 4
    assert len(evolution.candidates) == 1
    build = evolution.candidates[0]
    assert build.bundle.generation == 1
    # 번들 사본에 이미 있는 후보 세대는 덮어쓰지 않고 다음 빈 번호로 만든다(I-9).
    generations = agents / "blue-anvil" / "generations"
    assert build.bundle.generation_name not in before
    assert build.bundle.generation_name == f"g001-cand-{len(before)}"
    for name in before:
        assert (generations / name).is_dir()
    assert build.path.is_dir()
    summary = evolution.as_dict()
    assert summary["schema"] == "evolution-v1"
    assert len(summary["reflections"]) == 4


def _accounting_row(
    order_validity: float, cost: int, over_cap: int, max_prompt: int
) -> EngagementRow:
    moe = MoeValues(
        objective_attainment=700, force_preservation=800, readiness=900, mission_success=True
    )
    return EngagementRow(
        match_id="m-t-01",
        season_id="t-s",
        rung=1,
        seed=7,
        seed_set="evol",
        entrant="blue-anvil",
        entrant_generation=0,
        entrant_side="BLUE",
        anchor="anchor-rulebot-strong",
        anchor_side="RED",
        ticks=400,
        ended="tick limit",
        winner=None,
        score={"BLUE": 100, "RED": 100},
        entrant_moe=moe,
        anchor_moe=moe,
        order_validity=order_validity,
        anchor_order_validity=1.0,
        cost_usd_micro=cost,
        over_cap_actual=over_cap,
        max_prompt_tokens=max_prompt,
        entrant_decisions=10,
        entrant_fallback_decisions=0,
        entrant_model_calls=10,
        entrant_no_tier_fits=0,
        ontology_hash="abc",
        approval_enabled=False,
        entrant_reject_rate=None,
        anchor_reject_rate=None,
        entrant_modify_rate=0.0,
        anchor_modify_rate=0.0,
        entrant_credit_mean_milli=None,
        anchor_credit_mean_milli=None,
    )


def test_entrant_accounting_ignores_the_anchor() -> None:
    """앵커의 고비용·초과 프롬프트가 후보 G-3·G-4·G-8을 오염하지 않는다(#28)."""
    metrics = {
        "order_validity_by_side": {"BLUE": 1.0, "RED": 0.1},
        "llm": {
            "BLUE": {"cost_usd_micro": 120, "orders_dropped": 0},
            "RED": {"cost_usd_micro": 900, "orders_dropped": 3},
        },
    }
    routing_rows = [
        {
            "side": "BLUE",
            "chosen_tier": "fast",
            "prompt_budget": {"estimated_tokens": 1000},
        },
        {
            "side": "BLUE",
            "chosen_tier": "fast",
            "prompt_budget": {"estimated_tokens": 2100},
        },
        {
            "side": "RED",
            "chosen_tier": "deep",
            "prompt_budget": {"estimated_tokens": 5000},
        },
        {
            "side": "RED",
            "chosen_tier": "deep",
            "prompt_budget": {"estimated_tokens": 4500},
        },
    ]
    cost, over_cap, max_prompt = entrant_accounting(
        metrics=metrics,
        routing_rows=routing_rows,
        entrant_side="BLUE",
        prompt_cap_tokens=2200,
    )
    assert (cost, over_cap, max_prompt) == (120, 0, 2100)
    row = _accounting_row(metrics["order_validity_by_side"]["BLUE"], cost, over_cap, max_prompt)
    assert g3_validity([row]).status == "pass"
    assert g4_cost([row], 120).status == "pass"
    assert g8_prompt_cap([row]).status == "pass"


def test_entrant_accounting_does_not_mask_a_bad_entrant() -> None:
    """반대로 앵커가 깨끗해도 후보의 무효 명령·초과 프롬프트는 그대로 드러난다(#28)."""
    metrics = {
        "order_validity_by_side": {"BLUE": 0.5, "RED": 1.0},
        "llm": {
            "BLUE": {"cost_usd_micro": 500, "orders_dropped": 0},
            "RED": {"cost_usd_micro": 10, "orders_dropped": 0},
        },
    }
    routing_rows = [
        {
            "side": "BLUE",
            "chosen_tier": "deep",
            "prompt_budget": {"estimated_tokens": 3000},
        },
        {
            "side": "RED",
            "chosen_tier": "fast",
            "prompt_budget": {"estimated_tokens": 900},
        },
    ]
    cost, over_cap, max_prompt = entrant_accounting(
        metrics=metrics,
        routing_rows=routing_rows,
        entrant_side="BLUE",
        prompt_cap_tokens=2200,
    )
    assert (cost, over_cap, max_prompt) == (500, 1, 3000)
    row = _accounting_row(metrics["order_validity_by_side"]["BLUE"], cost, over_cap, max_prompt)
    assert g3_validity([row]).status == "fail"
    assert g4_cost([row], 100).status == "fail"
    assert g8_prompt_cap([row]).status == "fail"


def test_credit_mean_matches_eval_eligible_filter() -> None:
    """`credit_mean`은 워밍업(300틱 미만)·절단 행을 뺀다 — `harness/credit.py` 기준(#28)."""
    text = "\n".join(
        json.dumps(row)
        for row in (
            {"tick": 299, "credit_milli": 900, "truncated_short": False, "truncated_long": False},
            {"tick": 300, "credit_milli": -100, "truncated_short": False, "truncated_long": False},
            {"tick": 400, "credit_milli": -500, "truncated_short": True, "truncated_long": False},
            {"tick": 500, "credit_milli": 700, "truncated_short": False, "truncated_long": True},
            {"tick": 600, "credit_milli": -300, "truncated_short": False, "truncated_long": False},
        )
    )
    assert credit_mean(text) == -200
    assert credit_mean("") is None
    assert credit_mean(json.dumps({"tick": 100, "credit_milli": 500})) is None


def test_evolve_with_zero_candidates_only_writes_proposals(tmp_path: Path) -> None:
    """`--apply 0`은 제안만 남긴다 — 후보 세대를 만들지 않는다(CLI 도움말과 같은 동작)."""
    spec = SeasonSpec.from_toml(write_season(tmp_path))
    agents = tmp_path / "agents"
    shutil.copytree(Path("opeval/agents/blue-anvil"), agents / "blue-anvil")
    shutil.copytree(Path("opeval/agents/anchor-rulebot-strong"), agents / "anchor-rulebot-strong")
    runner = SeasonRunner(spec, agents_root=agents, runs_root=tmp_path / "runs")
    result = runner.run()
    out = tmp_path / "out"
    write_result(out, result)
    before = sorted(path.name for path in (agents / "blue-anvil" / "generations").iterdir())

    evolution = evolve(
        result.entrant,
        runs_root=tmp_path / "runs",
        out_dir=out,
        rows=result.rungs[0].rows,
        candidates=0,
    )

    assert evolution.proposals_path.is_file()
    assert evolution.candidates == ()
    after = sorted(path.name for path in (agents / "blue-anvil" / "generations").iterdir())
    assert after == before


def test_credit_mean_excludes_fallback_decisions() -> None:
    """폴백 결정은 하네스 안전망이 낸 것 — 후보의 신용이 아니다(§4.11, #19)."""
    text = "\n".join(
        json.dumps(row)
        for row in (
            {"tick": 400, "credit_milli": 100, "fallback": False},
            {"tick": 400, "credit_milli": 300, "fallback": False},
            {"tick": 400, "credit_milli": 900, "fallback": True},
        )
    )
    assert credit_mean(text) == 200
    assert credit_mean(json.dumps({"tick": 400, "credit_milli": 900, "fallback": True})) is None


def test_decision_counts() -> None:
    """G-12의 입력 — 집계 대상 결정 수와 그중 폴백 결정 수(#19)."""
    text = "\n".join(
        json.dumps(row)
        for row in (
            {"tick": 400, "side": "BLUE", "decision_seq": 0, "fallback": False},
            {"tick": 400, "side": "BLUE", "decision_seq": 1, "fallback": True},
            {"tick": 400, "side": "BLUE", "decision_seq": 2, "fallback": True},
            {"tick": 100, "side": "BLUE", "decision_seq": 3, "fallback": True},
            {
                "tick": 400,
                "side": "BLUE",
                "decision_seq": 4,
                "fallback": True,
                "truncated_long": True,
            },
        )
    )
    assert decision_counts(text) == (3, 2)
    assert decision_counts("") == (0, 0)


def test_match_id_keeps_short_names_readable() -> None:
    """짧은 시즌·세대는 해시 없이 읽히는 이름을 유지한다(#21)."""
    assert _match_id("t-s", "evol", 7, "BLUE", "r10", generation="g000") == "m-t-s-g000-e07br10"


def test_match_id_separates_seasons_generations_and_candidates() -> None:
    """같은 12자 접두의 시즌·다른 세대·같은 세대의 다른 후보가 겹치지 않는다(#21)."""
    base = _match_id("s-2026-12-a", "evol", 7, "BLUE", "r10", generation="g000")
    real = _match_id("s-2026-12-a-real", "evol", 7, "BLUE", "r10", generation="g000")
    next_gen = _match_id("s-2026-12-a", "evol", 7, "BLUE", "r10", generation="g001-cand-2")
    other_cand = _match_id("s-2026-12-a", "evol", 7, "BLUE", "r10", generation="g001-cand-3")
    assert len({base, real, next_gen, other_cand}) == 4


def test_match_id_stays_artifact_safe_when_names_are_long() -> None:
    """잘린 이름에도 해시가 붙어 `runs/{match_id}` 패턴(32자)을 넘지 않는다(#21)."""
    long_id = _match_id(
        "s-2026-12-a-real-very-long-season-name",
        "holdout",
        100,
        "RED",
        "r30",
        generation="g001-cand-2-extra-long",
    )
    assert MATCH_ID_PATTERN.match(long_id) is not None
    assert len(long_id) <= 34
