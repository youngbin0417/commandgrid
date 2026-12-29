"""단위: 승격 게이트 G-1~G-11·롤백 — 설계 §10.6·§10.7 (P4-8).

각 게이트는 **경계값**에서 뒤집히는지를 본다(통과/실패가 한 단위 차이로 갈리는 지점). 합성 행을
쓰므로 교전을 돌리지 않는다 — 산식만 검증하고, 배관(시즌 실행)은 `test_opeval_season.py`가 맡는다.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from commandgrid.evals.opeval.archive import (
    ArchiveEntry,
    ArchiveError,
    log_bin,
    pointer_history,
    promote,
    record,
    rollback,
)
from commandgrid.evals.opeval.bundle import (
    current_generation,
    load_bundle,
    parse_generation,
    read_pointer,
    write_bundle,
    write_pointer,
)
from commandgrid.evals.opeval.gate import (
    CONTRACT_LADDER,
    GateVerdict,
    early_elimination,
    evaluate,
    g1_structure,
    g2_noninferiority,
    g3_validity,
    g4_cost,
    g5_holdout,
    g6_sample,
    g7_noise,
    g8_prompt_cap,
    g9_catalog,
    g10_operator,
    g11_rationale,
    g12_fallback_share,
    g13_anchor_frozen,
    load_verdict,
)
from commandgrid.evals.opeval.moe import MoeValues
from commandgrid.evals.opeval.season import (
    SEASON_SCHEMA,
    EngagementRow,
    Participant,
    RungResult,
    SeasonResult,
    SeasonSpec,
    result_hashes,
    stored_result_hashes,
    write_result,
)


def copy_bundle(tmp_path: Path) -> Path:
    """커밋된 g000 번들을 임시 디렉터리로 복사한다(테스트가 원본을 건드리지 않게)."""
    import shutil

    target = tmp_path / "agents" / "blue-anvil" / "generations" / "g000"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(BLUE, target)
    return target


BLUE = Path("opeval/agents/blue-anvil/generations/g000")
ANCHOR = Path("opeval/agents/anchor-rulebot-stub/generations/g000")
#: 합성 행의 앵커 지문 — `_season`이 같은 값으로 핀한다(#30, G-13).
ANCHOR_HASH = "anchor-hash"


def moe(
    *,
    success: bool = True,
    coverage: int | None = None,
    dropped: int = 0,
) -> MoeValues:
    return MoeValues(
        objective_attainment=700,
        force_preservation=800,
        readiness=900,
        mission_success=success,
        rationale_coverage_milli=coverage,
        rationale_dropped=dropped,
    )


def row(
    *,
    match_id: str = "m-t-01",
    seed: int = 7,
    seed_set: str = "evol",
    entrant_side: str = "BLUE",
    entrant_success: bool = True,
    anchor_success: bool = True,
    order_validity: float = 0.99,
    anchor_order_validity: float = 1.0,
    cost_usd_micro: int = 100,
    over_cap_actual: int = 0,
    max_prompt_tokens: int = 1_900,
    entrant_decisions: int = 10,
    entrant_fallback_decisions: int = 0,
    entrant_model_calls: int = 10,
    entrant_no_tier_fits: int = 0,
    ontology_hash: str = "abc",
    approval_enabled: bool = False,
    entrant_reject_rate: float | None = None,
    anchor_reject_rate: float | None = None,
    entrant_modify_rate: float | None = 0.0,
    anchor_modify_rate: float | None = 0.0,
    coverage: int | None = None,
    dropped: int = 0,
    entrant_credit: int | None = None,
    anchor_credit: int | None = None,
    anchor_bundle_hash: str = ANCHOR_HASH,
    entrant_bundle_hash: str = "entrant-hash",
) -> EngagementRow:
    return EngagementRow(
        match_id=match_id,
        season_id="t-s",
        rung=1,
        seed=seed,
        seed_set=seed_set,  # type: ignore[arg-type]
        entrant="blue-anvil",
        entrant_generation=0,
        entrant_side=entrant_side,  # type: ignore[arg-type]
        anchor="anchor-rulebot-stub",
        anchor_side="RED" if entrant_side == "BLUE" else "BLUE",
        ticks=400,
        ended="tick limit",
        winner=None,
        score={"BLUE": 100, "RED": 100},
        entrant_moe=moe(success=entrant_success, coverage=coverage, dropped=dropped),
        anchor_moe=moe(success=anchor_success),
        order_validity=order_validity,
        anchor_order_validity=anchor_order_validity,
        cost_usd_micro=cost_usd_micro,
        over_cap_actual=over_cap_actual,
        max_prompt_tokens=max_prompt_tokens,
        entrant_decisions=entrant_decisions,
        entrant_fallback_decisions=entrant_fallback_decisions,
        entrant_model_calls=entrant_model_calls,
        entrant_no_tier_fits=entrant_no_tier_fits,
        ontology_hash=ontology_hash,
        approval_enabled=approval_enabled,
        entrant_reject_rate=entrant_reject_rate,
        anchor_reject_rate=anchor_reject_rate,
        entrant_modify_rate=entrant_modify_rate,
        anchor_modify_rate=anchor_modify_rate,
        entrant_credit_mean_milli=entrant_credit,
        anchor_credit_mean_milli=anchor_credit,
        anchor_bundle_hash=anchor_bundle_hash,
        entrant_bundle_hash=entrant_bundle_hash,
    )


def rung(rows: list[EngagementRow], *, n: int = 1, stopped: bool = False) -> RungResult:
    return RungResult(rung=1, n=n, rows=tuple(rows), stopped_by_budget=stopped)


# ---------------------------------------------------------------------------
# G-1 구조
# ---------------------------------------------------------------------------


def test_g1_passes_for_a_valid_bundle() -> None:
    check = g1_structure(load_bundle(BLUE))
    assert check.status == "pass"
    assert check.value["bundle_hash"]


def test_g1_fails_with_problems() -> None:
    check = g1_structure(load_bundle(BLUE), ["max_orders_cap: 20 > 12"])
    assert check.status == "fail"
    assert "max_orders_cap" in check.detail


# ---------------------------------------------------------------------------
# G-2 비열등 — 3%p 경계
# ---------------------------------------------------------------------------


def _success_rows(entrant: int, anchor: int, n: int = 10) -> list[EngagementRow]:
    rows: list[EngagementRow] = []
    for index in range(n):
        rows.append(
            row(
                match_id=f"m-t-{index:02d}",
                seed=index,
                entrant_success=index < entrant,
                anchor_success=index < anchor,
            )
        )
    return rows


def test_g2_allows_exactly_three_points() -> None:
    # 앵커 100/100, 참가자 97/100 → 정확히 -3.0%p — 경계는 통과다.
    check = g2_noninferiority(_success_rows(97, 100, n=100))
    assert check.value["drop_pp"] == 3.0
    assert check.status == "pass"


def test_g2_fails_below_three_points() -> None:
    # 앵커 100/100, 참가자 96/100 → -4.0%p.
    check = g2_noninferiority(_success_rows(96, 100, n=100))
    assert check.status == "fail"
    assert check.value["drop_pp"] == 4.0


def test_g2_is_not_applicable_without_rows() -> None:
    assert g2_noninferiority([]).status == "not_applicable"


# ---------------------------------------------------------------------------
# G-3 유효율 바닥
# ---------------------------------------------------------------------------


def test_g3_boundary() -> None:
    assert g3_validity([row(order_validity=0.95)]).status == "pass"
    bad = g3_validity([row(order_validity=0.95), row(match_id="m-t-02", order_validity=0.9499)])
    assert bad.status == "fail"
    assert bad.value["min"] == 0.9499


# ---------------------------------------------------------------------------
# G-12 폴백 결정 비율 (#19)
# ---------------------------------------------------------------------------


def test_g12_fails_when_half_of_the_decisions_are_fallback() -> None:
    """폴백이 절반이면 후보의 시즌이 아니다 — 경계값 50%에서 뒤집힌다."""
    assert g12_fallback_share([row(entrant_fallback_decisions=4)]).status == "pass"
    boundary = g12_fallback_share([row(entrant_fallback_decisions=5)])
    assert boundary.status == "fail"
    assert boundary.value["fallback_share"] == 0.5


def test_g12_fails_when_every_decision_is_fallback() -> None:
    """P4-10 실측의 g001 재현 — 24/24 `no_tier_fits`면 탈락한다."""
    check = g12_fallback_share(
        [
            row(
                entrant_decisions=24,
                entrant_fallback_decisions=24,
                entrant_model_calls=0,
                entrant_no_tier_fits=24,
            )
        ]
    )
    assert check.status == "fail"
    assert check.value["entrant_model_calls"] == 0


def test_g12_flags_review_when_the_model_is_never_called() -> None:
    """모델 호출 0회는 탈락이 아니다 — 자체 워크플로우 후보는 사람 검토로 넘어간다."""
    check = g12_fallback_share(
        [row(entrant_decisions=10, entrant_fallback_decisions=0, entrant_model_calls=0)]
    )
    assert check.status == "pass"
    assert check.review is True


def test_g12_is_not_applicable_without_decisions() -> None:
    assert g12_fallback_share([row(entrant_decisions=0)]).status == "not_applicable"
    assert g12_fallback_share([]).status == "not_applicable"


# ---------------------------------------------------------------------------
# G-4 비용
# ---------------------------------------------------------------------------


def test_g4_boundary_and_missing_baseline() -> None:
    rows = [row(cost_usd_micro=120)]
    assert g4_cost(rows, None).status == "not_applicable"
    assert g4_cost(rows, 100).status == "pass"  # +20%
    assert g4_cost([row(cost_usd_micro=121)], 100).status == "fail"


# ---------------------------------------------------------------------------
# G-5 held-out
# ---------------------------------------------------------------------------


def test_g5_checks_holdout_validity_too() -> None:
    good = [row(seed=27, seed_set="holdout")]
    assert g5_holdout(good).status == "pass"
    bad = [row(seed=27, seed_set="holdout", order_validity=0.5)]
    assert g5_holdout(bad).status == "fail"
    assert g5_holdout([]).status == "not_applicable"


# ---------------------------------------------------------------------------
# G-6 표본
# ---------------------------------------------------------------------------


def test_g6_requires_the_contract_ladder() -> None:
    contract = tuple(
        RungResult(
            rung=index,
            n=size,
            rows=tuple(
                row(match_id=f"m-t-{index}-{i}", entrant_side="BLUE" if i % 2 else "RED")
                for i in range(size * 2)
            ),
        )
        for index, size in enumerate(CONTRACT_LADDER, start=1)
    )
    assert g6_sample(contract).status == "pass"
    short = (RungResult(rung=1, n=2, rows=(row(),)),)
    assert g6_sample(short).status == "fail"


# ---------------------------------------------------------------------------
# G-7 노이즈
# ---------------------------------------------------------------------------


def test_g7_decisive_when_intervals_separate() -> None:
    rows = _success_rows(10, 0)
    assert g7_noise(rows).status == "pass"
    assert g7_noise(rows).value["ci_overlap"] is False


def test_g7_tie_needs_a_baseline_to_break() -> None:
    rows = _success_rows(5, 5)  # 같은 성공률 — CI가 겹친다
    assert g7_noise(rows).status == "not_applicable"  # 기준선이 없으면 순위를 정하지 않는다
    assert g7_noise(rows, baseline_micro=100).status == "fail"  # 동률 + 같거나 비싼 비용
    assert g7_noise(rows, baseline_micro=200).status == "pass"  # 동률 + 더 싸다


# ---------------------------------------------------------------------------
# G-8·G-9 구조
# ---------------------------------------------------------------------------


def test_g8_counts_over_cap_calls() -> None:
    assert g8_prompt_cap([row()]).status == "pass"
    assert g8_prompt_cap([row(over_cap_actual=1)]).status == "fail"


def test_g9_requires_one_catalog() -> None:
    assert g9_catalog([row(), row(match_id="m-t-02")]).status == "pass"
    check = g9_catalog([row(), row(match_id="m-t-02", ontology_hash="def")])
    assert check.status == "fail"
    assert check.value["ontology_hashes"] == ["abc", "def"]


# ---------------------------------------------------------------------------
# G-10 오퍼레이터 개입 — 플래그이지 탈락이 아니다
# ---------------------------------------------------------------------------


def test_g10_is_not_applicable_without_approval() -> None:
    assert g10_operator([row()]).status == "not_applicable"


def test_g10_flags_review_above_ten_points() -> None:
    ok = [row(approval_enabled=True, entrant_reject_rate=0.10, anchor_reject_rate=0.05)]
    assert g10_operator(ok).status == "pass"
    assert g10_operator(ok).review is False
    flagged = [row(approval_enabled=True, entrant_reject_rate=0.30, anchor_reject_rate=0.05)]
    check = g10_operator(flagged)
    assert check.status == "pass"
    assert check.review is True
    assert "human review" in check.detail


# ---------------------------------------------------------------------------
# G-11 근거 품질
# ---------------------------------------------------------------------------


def test_g11_not_applicable_without_coa() -> None:
    assert g11_rationale([row()]).status == "not_applicable"


def test_g11_boundary_on_coverage_and_dropped() -> None:
    assert g11_rationale([row(coverage=950)]).status == "pass"
    assert g11_rationale([row(coverage=949)]).status == "fail"
    assert g11_rationale([row(coverage=1000, dropped=1)]).status == "fail"


# ---------------------------------------------------------------------------
# G-13 앵커 동결 (#30)
# ---------------------------------------------------------------------------


def test_g13_passes_when_every_engagement_used_the_pinned_anchor() -> None:
    check = g13_anchor_frozen([row(), row(match_id="m-t-02")], {"anchor-rulebot-stub": ANCHOR_HASH})
    assert check.status == "pass"
    assert check.value["pins"] == {"anchor-rulebot-stub": ANCHOR_HASH}


def test_g13_fails_when_the_anchor_changed_mid_season() -> None:
    """라벨이 같아도 바이트가 다르면 기준선이 이동한 것이다(#30)."""
    check = g13_anchor_frozen(
        [row(), row(match_id="m-t-02", anchor_bundle_hash="other-hash")],
        {"anchor-rulebot-stub": ANCHOR_HASH},
    )
    assert check.status == "fail"
    assert check.value["drifted"]
    assert "anchor changed mid-season" in check.detail


def test_g13_fails_without_a_pin_or_a_recorded_hash() -> None:
    """핀도 없고 기록도 없으면 "고정 앵커"라고 말할 수 없다 — 값 없는 통과를 쓰지 않는다."""
    assert g13_anchor_frozen([row()], {}).status == "fail"
    unrecorded = g13_anchor_frozen(
        [row(anchor_bundle_hash="")], {"anchor-rulebot-stub": ANCHOR_HASH}
    )
    assert unrecorded.status == "fail"
    assert unrecorded.value["unrecorded"] == ["anchor-rulebot-stub"]


def test_g13_is_not_applicable_without_rows() -> None:
    assert g13_anchor_frozen([], {"anchor-rulebot-stub": ANCHOR_HASH}).status == "not_applicable"


def test_evaluate_reports_g13_from_the_season_pin() -> None:
    report = evaluate(_season([row()]), bundle=load_bundle(BLUE))
    assert [check.gate_id for check in report.gates][-1] == "G-13"
    assert report.gates[-1].status == "pass"


def test_evaluate_fails_g13_when_the_anchor_drifts() -> None:
    report = evaluate(_season([row(anchor_bundle_hash="other-hash")]), bundle=load_bundle(BLUE))
    assert "G-13" in report.failed_ids()
    assert report.promotable is False


# ---------------------------------------------------------------------------
# 조기 탈락·전체 판정
# ---------------------------------------------------------------------------


def test_early_elimination_stops_on_contract_breach() -> None:
    assert early_elimination(rung([row()])) is None
    assert early_elimination(rung([row(order_validity=0.5)])) is not None
    assert early_elimination(rung([row(over_cap_actual=2)])) is not None


def test_early_elimination_stops_on_a_fallback_heavy_rung() -> None:
    """폴백이 절반 이상이면 다음 rung에 예산을 쓰지 않는다(#19, G-12)."""
    assert early_elimination(rung([row(entrant_fallback_decisions=4)])) is None
    stopped = early_elimination(rung([row(entrant_fallback_decisions=5)]))
    assert stopped is not None
    assert "G-12" in stopped


def _season(
    rows: list[EngagementRow], *, truncated: bool = False, stopped: str | None = None
) -> SeasonResult:
    spec = SeasonSpec(
        id="t-s",
        scenario="sc-east-coast-01",
        seeds=(7, 8),
        holdout=(27, 28),
        entrant=Participant(bundle="blue-anvil", side="BLUE"),
        anchors=(
            Participant(bundle="anchor-rulebot-stub", side="RED", anchor_id="anchor-rulebot-stub"),
        ),
        ticks=400,
    )
    return SeasonResult(
        spec=spec,
        entrant=load_bundle(BLUE),
        rungs=(rung(rows),),
        truncated=truncated,
        stopped_reason=stopped,
        budget={"limit_usd": None, "spent_usd": 0.0, "stopped_early": False},
        anchor_pins={"anchor-rulebot-stub": ANCHOR_HASH},
    )


def test_evaluate_blocks_promotion_when_truncated() -> None:
    rows = _success_rows(5, 5)
    report = evaluate(_season(rows, truncated=True, stopped="budget"), bundle=load_bundle(BLUE))
    assert report.promotable is False
    assert report.truncated is True


def test_evaluate_moe_and_credit_flags() -> None:
    rows = [row(entrant_credit=10, anchor_credit=100)]
    report = evaluate(_season(rows), bundle=load_bundle(BLUE))
    assert report.credit["regression"] is True
    assert "credit_regression" in report.flags
    assert report.moe["entrant"]["objective_attainment"] == 700


@pytest.mark.parametrize(
    ("anchor_credit", "entrant_credit", "expected"),
    [
        (100, 95, False),
        (-55, -55, False),
        (-50, -500, True),
        (-55, -500, True),
        (0, -100, True),
        (0, -10, False),
        (-55, 50, False),
    ],
)
def test_credit_regression_handles_zero_or_negative_baseline(
    anchor_credit: int, entrant_credit: int, expected: bool
) -> None:
    """앵커 신용 평균이 0 이하이면 상대 비율 대신 절대 하락폭으로 판정한다(#32)."""
    rows = [row(entrant_credit=entrant_credit, anchor_credit=anchor_credit)]
    report = evaluate(_season(rows), bundle=load_bundle(BLUE))
    assert report.credit["basis"] == "measured"
    assert report.credit["regression"] is expected
    assert ("credit_regression" in report.flags) is expected


def test_gate_report_is_deterministic() -> None:
    rows = _success_rows(5, 5)
    first = evaluate(_season(rows), bundle=load_bundle(BLUE))
    second = evaluate(_season(rows), bundle=load_bundle(BLUE))
    assert first.json() == second.json()
    assert first.digest() == second.digest()


def test_verdict_round_trip(tmp_path: Path) -> None:
    report = evaluate(_season(_success_rows(5, 5)), bundle=load_bundle(BLUE))
    path = report.write(tmp_path / "gate.json")
    verdict = load_verdict(path)
    assert verdict.promotable == report.promotable
    assert verdict.failed_ids() == report.failed_ids()
    assert verdict.digest == report.digest()
    assert verdict.bundle_hash == report.bundle_hash
    assert verdict.candidate == report.candidate
    assert verdict.season_spec_hash == report.season_spec_hash != ""
    assert verdict.season_result_hash == report.season_result_hash != ""
    with pytest.raises(FileNotFoundError):
        load_verdict(tmp_path / "missing.json")
    (tmp_path / "bad.json").write_text(json.dumps({"schema": "nope"}), encoding="utf-8")
    with pytest.raises(ValueError):
        load_verdict(tmp_path / "bad.json")


def test_load_verdict_rejects_an_edited_gate_json(tmp_path: Path) -> None:
    """`digest`를 다시 세지 않으면 손으로 고친 `gate.json`이 게이트를 통과한 것처럼 보인다(#27)."""
    report = evaluate(_season(_success_rows(5, 5)), bundle=load_bundle(BLUE))
    path = report.write(tmp_path / "gate.json")
    payload = json.loads(path.read_text(encoding="utf-8"))
    payload["candidate"] = "g999-cand-9"
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="digest mismatch"):
        load_verdict(path)
    # `digest`가 아예 없어도 믿지 않는다.
    edited = json.loads(path.read_text(encoding="utf-8"))
    edited.pop("digest")
    path.write_text(
        json.dumps(edited, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    with pytest.raises(ValueError, match="digest mismatch"):
        load_verdict(path)


# ---------------------------------------------------------------------------
# 아카이브·승격·롤백
# ---------------------------------------------------------------------------


def test_log_bin_is_logarithmic_for_cost() -> None:
    assert log_bin(0) == 0
    assert log_bin(1) == 0
    assert log_bin(2) == 1
    assert log_bin(4) == 2
    assert log_bin(16) == 4
    assert log_bin(63) == 5
    assert log_bin(10_000) == 5
    assert log_bin(1000, maximum=1000) == 5


def test_archive_keeps_the_better_entry_per_cell(tmp_path: Path) -> None:
    weak = ArchiveEntry("g001-cand-1", 1, "aaa", False, 0.9, 0, "t-s")
    strong = ArchiveEntry("g001-cand-2", 1, "bbb", True, 0.9, 0, "t-s")
    assert weak.descriptor == strong.descriptor
    path = record(tmp_path, [weak, strong])
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert [cell["candidate"] for cell in payload["cells"]] == ["g001-cand-2"]


def _candidate(bundle_dir: Path, *, name: str = "g001-cand-1", generation: int = 1) -> Path:
    """g000을 복사해 후보 세대 하나를 만든다 — 세대 번호가 달라 `bundle_hash`도 다르다."""
    candidate = bundle_dir.parent / name
    candidate.mkdir()
    for file in ("bundle.toml", "playbook.md", "memory.jsonl"):
        text = (bundle_dir / file).read_text(encoding="utf-8")
        if file == "bundle.toml":
            text = text.replace("generation = 0", f"generation = {generation}")
        (candidate / file).write_text(text, encoding="utf-8")
    return candidate


def _binding_result() -> SeasonResult:
    return _season(_success_rows(5, 5))


def _season_dir(root: Path, result: SeasonResult | None = None) -> Path:
    out = root / "season-run"
    write_result(out, result or _binding_result())
    return out


def _evidence(
    candidate_dir: Path,
    *,
    provider_mode: str = "real",
    promotable: bool = True,
    season_result: SeasonResult | None = None,
) -> GateVerdict:
    """후보 디렉터리에서 바로 만든 증거 — 바인딩 필드를 모두 제대로 채운다."""
    bundle = load_bundle(candidate_dir)
    result = season_result or _binding_result()
    spec_hash, result_hash = result_hashes(result)
    return GateVerdict(
        candidate=bundle.generation_name,
        bundle_id=bundle.bundle_id,
        bundle_hash=bundle.bundle_hash,
        season_id=result.spec.id,
        provider_mode=provider_mode,
        promotable=promotable,
        failed=(),
        digest="x",
        season_spec_hash=spec_hash,
        season_result_hash=result_hash,
    )


def test_promote_refuses_without_a_passing_gate(tmp_path: Path) -> None:
    bundle_dir = copy_bundle(tmp_path)
    candidate = _candidate(bundle_dir)
    verdict = _evidence(candidate, promotable=False)
    with pytest.raises(ArchiveError):
        promote(
            tmp_path / "agents",
            "blue-anvil",
            "g001-cand-1",
            verdict,
            season_dir=_season_dir(tmp_path),
        )


def test_promote_rejects_another_candidates_evidence(tmp_path: Path) -> None:
    """재현 1 — 다른 후보의 `gate.json`으로는 포인터를 옮기지 못한다(#27)."""
    bundle_dir = copy_bundle(tmp_path)
    first = _candidate(bundle_dir, name="g001-cand-1", generation=1)
    _candidate(bundle_dir, name="g002-cand-1", generation=2)
    with pytest.raises(ArchiveError, match="candidate"):
        promote(
            tmp_path / "agents",
            "blue-anvil",
            "g002-cand-1",
            _evidence(first),
            season_dir=_season_dir(tmp_path),
        )
    assert read_pointer(tmp_path / "agents" / "blue-anvil") is None


def test_promote_rejects_evidence_after_the_candidate_is_rebuilt(tmp_path: Path) -> None:
    """재현 2 — 후보를 다시 쓰면 옛 증거(과 `gate.json` 자체)가 무효다(#27)."""
    bundle_dir = copy_bundle(tmp_path)
    candidate = _candidate(bundle_dir)
    verdict = _evidence(candidate)
    (candidate / "gate.json").write_text("{}\n", encoding="utf-8")
    (candidate / "archive.json").write_text("{}\n", encoding="utf-8")
    bundle = load_bundle(candidate)
    write_bundle(
        candidate,
        bundle.manifest,
        bundle.playbook,
        [*bundle.memory, "Keep the reserve until the enemy commits."],
    )
    # 같은 경로의 증거 파일은 지워진다 — 게이트를 다시 돌리기 전에는 증거가 없다.
    assert not (candidate / "gate.json").exists()
    assert not (candidate / "archive.json").exists()
    assert load_bundle(candidate).bundle_hash != verdict.bundle_hash
    with pytest.raises(ArchiveError, match="bundle_hash"):
        promote(
            tmp_path / "agents",
            "blue-anvil",
            "g001-cand-1",
            verdict,
            season_dir=_season_dir(tmp_path),
        )


def test_promote_rejects_fixture_evidence_without_an_explicit_opt_in(tmp_path: Path) -> None:
    """T0(룰봇) 시즌의 성공은 성능이 아니다(I-10) — 기본 경로는 `real`만 승격한다(#27)."""
    bundle_dir = copy_bundle(tmp_path)
    candidate = _candidate(bundle_dir)
    verdict = _evidence(candidate, provider_mode="fixture")
    season_dir = _season_dir(tmp_path)
    with pytest.raises(ArchiveError, match="provider_mode"):
        promote(
            tmp_path / "agents",
            "blue-anvil",
            "g001-cand-1",
            verdict,
            season_dir=season_dir,
        )
    assert read_pointer(tmp_path / "agents" / "blue-anvil") is None
    # 포인터 기계장치만 시험하는 자리는 명시적으로 열 수 있다.
    move = promote(
        tmp_path / "agents",
        "blue-anvil",
        "g001-cand-1",
        verdict,
        season_dir=season_dir,
        allow_non_real=True,
    )
    assert move.to_generation == "g001-cand-1"
    assert "(fixture)" in (tmp_path / "agents" / "blue-anvil" / "releases.md").read_text(
        encoding="utf-8"
    )


def test_promote_and_rollback_move_only_the_pointer(tmp_path: Path) -> None:
    bundle_dir = copy_bundle(tmp_path)
    parent = load_bundle(bundle_dir)
    candidate = _candidate(bundle_dir)
    root = tmp_path / "agents" / "blue-anvil"
    verdict = _evidence(candidate)
    move = promote(
        tmp_path / "agents",
        "blue-anvil",
        "g001-cand-1",
        verdict,
        season_dir=_season_dir(tmp_path),
    )
    assert move.to_generation == "g001-cand-1"
    assert current_generation(root).name == "g001-cand-1"  # type: ignore[union-attr]
    pointer = read_pointer(root)
    assert pointer is not None
    assert [entry["action"] for entry in pointer["history"]] == ["promote"]
    # 파일은 지우지 않는다(I-9).
    assert (bundle_dir / "bundle.toml").is_file()

    back = rollback(tmp_path / "agents", "blue-anvil", to="g000")
    assert back.to_generation == "g000"
    assert current_generation(root) == parse_generation("g000")
    assert [entry["action"] for entry in pointer_history(tmp_path / "agents", "blue-anvil")] == [
        "promote",
        "rollback",
    ]
    releases = (root / "releases.md").read_text(encoding="utf-8")
    assert "promote: g001-cand-1 <- g000" in releases
    assert "rollback: g000 <- g001-cand-1" in releases
    assert parent.generation == 0


def test_rollback_rejects_unknown_generation(tmp_path: Path) -> None:
    copy_bundle(tmp_path)
    with pytest.raises(ArchiveError):
        rollback(tmp_path / "agents", "blue-anvil", to="g009")
    with pytest.raises(ArchiveError):
        rollback(tmp_path / "agents", "blue-anvil", to="nope")


def test_pointer_write_is_deterministic(tmp_path: Path) -> None:
    root = tmp_path / "agents" / "blue-anvil"
    bundle = load_bundle(copy_bundle(tmp_path))
    write_pointer(root, bundle=bundle, action="promote", previous=None)
    first = (root / "pointer.json").read_text(encoding="utf-8")
    write_pointer(root, bundle=bundle, action="promote", previous=None)
    second = (root / "pointer.json").read_text(encoding="utf-8")
    assert json.loads(first)["history"] == json.loads(second)["history"][-1:]


def test_promote_refuses_a_candidate_that_starves_the_router(tmp_path: Path) -> None:
    """유효 여유를 남기지 않는 후보는 승격하지 않는다(#20, 설계 §13.1 O-2)."""
    bundle_dir = copy_bundle(tmp_path)
    candidate = _candidate(bundle_dir)
    manifest = (candidate / "bundle.toml").read_text(encoding="utf-8")
    (candidate / "bundle.toml").write_text(
        manifest.replace(
            "prior_p95_ms = { deep = 900, fast = 300 }", "prior_p95_ms = { fast = 1797 }"
        ),
        encoding="utf-8",
    )
    with pytest.raises(ArchiveError, match="prior_margin"):
        promote(
            tmp_path / "agents",
            "blue-anvil",
            "g001-cand-1",
            _evidence(candidate),
            season_dir=_season_dir(tmp_path),
        )
    assert read_pointer(tmp_path / "agents" / "blue-anvil") is None


# ---------------------------------------------------------------------------
# 증거의 시즌 바인딩 (implicit-contracts §2, #38)
# ---------------------------------------------------------------------------


def test_gate_report_binds_the_season_spec_and_result(tmp_path: Path) -> None:
    """`gate.json`은 시즌 스펙·결과 해시를 담고 `season.json`에서 다시 계산한 값과 같다."""
    result = _binding_result()
    bundle = load_bundle(BLUE)
    report = evaluate(result, bundle=bundle)
    assert len(report.season_spec_hash) == 64
    assert len(report.season_result_hash) == 64
    out = write_result(tmp_path / "s", result)
    assert stored_result_hashes(out) == result_hashes(result)
    assert stored_result_hashes(out) == (
        report.season_spec_hash,
        report.season_result_hash,
    )
    # 같은 시즌 두 번 실행 → gate.json 바이트·digest 동일(결정론).
    assert evaluate(result, bundle=bundle).json() == report.json()


def test_promote_rejects_stale_evidence_after_a_season_rerun(tmp_path: Path) -> None:
    """재현(§2 시즌 재실행): 같은 시즌 디렉터리를 다시 돌리면 옛 증거는 무효다."""
    bundle_dir = copy_bundle(tmp_path)
    candidate = _candidate(bundle_dir)
    original = _binding_result()
    season_dir = _season_dir(tmp_path, original)
    stale = _evidence(candidate, season_result=original)

    rerun = _season(_success_rows(7, 5))
    assert result_hashes(rerun)[0] == result_hashes(original)[0]
    assert result_hashes(rerun)[1] != result_hashes(original)[1]
    write_result(season_dir, rerun)

    with pytest.raises(ArchiveError, match="stale"):
        promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", stale, season_dir=season_dir)
    assert read_pointer(tmp_path / "agents" / "blue-anvil") is None

    fresh = _evidence(candidate, season_result=rerun)
    move = promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", fresh, season_dir=season_dir)
    assert move.to_generation == "g001-cand-1"


@pytest.mark.parametrize(
    "changes",
    [
        {"scenario": "sc-ridge-defense-01"},
        {"seeds": (9, 10)},
        {"holdout": (29, 30)},
        {
            "anchors": (
                Participant(
                    bundle="anchor-rulebot-strong",
                    side="RED",
                    anchor_id="anchor-rulebot-strong",
                ),
            )
        },
        {"cadence_ticks": 100},
        {"rungs": (1,)},
    ],
    ids=["scenario", "seeds", "holdout", "anchors", "cadence", "rungs"],
)
def test_promote_rejects_evidence_when_season_conditions_change(
    tmp_path: Path, changes: dict[str, object]
) -> None:
    """재현(§2 시나리오·시드·앵커 변경): 스펙이 바뀐 재실행은 옛 증거를 무효로 만든다."""
    bundle_dir = copy_bundle(tmp_path)
    candidate = _candidate(bundle_dir)
    original = _binding_result()
    season_dir = _season_dir(tmp_path, original)
    stale = _evidence(candidate, season_result=original)

    changed_spec = replace(original.spec, **changes)  # type: ignore[arg-type]
    rerun = replace(original, spec=changed_spec)
    write_result(season_dir, rerun)
    assert result_hashes(rerun)[0] != result_hashes(original)[0]

    with pytest.raises(ArchiveError, match="stale"):
        promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", stale, season_dir=season_dir)
    assert read_pointer(tmp_path / "agents" / "blue-anvil") is None


def test_promote_rejects_unbound_legacy_or_missing_season_evidence(tmp_path: Path) -> None:
    """해시 없는 옛 증거·없거나 깨진 `season.json`·손으로 고친 `season.json`은 거부한다(§3)."""
    bundle_dir = copy_bundle(tmp_path)
    candidate = _candidate(bundle_dir)
    original = _binding_result()
    season_dir = _season_dir(tmp_path, original)
    good = _evidence(candidate)

    legacy = replace(good, season_spec_hash="", season_result_hash="")
    with pytest.raises(ArchiveError, match="stale"):
        promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", legacy, season_dir=season_dir)

    (season_dir / "season.json").unlink()
    with pytest.raises(ArchiveError, match=r"season\.json"):
        promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", good, season_dir=season_dir)

    (season_dir / "season.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(ArchiveError, match=r"season\.json"):
        promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", good, season_dir=season_dir)

    write_result(season_dir, original)
    (season_dir / "season.json").write_text(
        json.dumps({"schema": "other", "season": {}, "rows": []}), encoding="utf-8"
    )
    with pytest.raises(ArchiveError, match=r"season\.json"):
        promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", good, season_dir=season_dir)

    write_result(season_dir, original)
    path = season_dir / "season.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["schema"] == SEASON_SCHEMA
    payload["season"]["scenario"] = "sc-edited-by-hand"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(ArchiveError, match="stale"):
        promote(tmp_path / "agents", "blue-anvil", "g001-cand-1", good, season_dir=season_dir)
    assert read_pointer(tmp_path / "agents" / "blue-anvil") is None
