"""통합: 2티어 교전 — `routing.jsonl` ↔ `orders.jsonl` ↔ `credit.{SIDE}.jsonl` 조인 (P4-4, §8.6).

주장은 네 가지다.

1. **행 수 == 결정 수**: 라우팅 행은 모든 지휘 결정에 하나씩 있고, 부르지 않은 결정도 남는다.
2. **조인 무결성**: 행의 `order_ids`는 같은 `(tick, side)`의 `orders.jsonl`에 실재하고,
   `chosen_tier="none"`이면 비어 있다. 신용 행의 `tier`는 라우팅 행의 `chosen_tier`와 같다.
3. **재현**: 같은 시드 두 판의 라우팅 **결정 필드**와 `credit.{SIDE}.jsonl` 바이트가 같다.
4. **대조군**: `fixed:deep`은 긴급도와 무관하게 `deep`만 쓰고, 사전이 데드라인을 못 맞추면
   아무 모델도 부르지 않는다(`none`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from commandgrid.harness.artifacts import ArtifactStore
from commandgrid.harness.routing import ROUTING_SCHEMA, RoutingLedger
from commandgrid.harness.runner import MatchConfig, MatchRunner

MATCH_ID = "m-s7-moment-router"
PRIORS = {"fast": 300, "deep": 900}


def _config(
    *,
    match_id: str = MATCH_ID,
    ticks: int = 1200,
    policy: str = "deadline_first",
    fixed_tier: str = "fast",
    priors: dict[str, int] | None = None,
) -> MatchConfig:
    return MatchConfig(
        match_id=match_id,
        scenario="sc-east-coast-01",
        seed=7,
        time_limit_ticks=ticks,
        beachhead_ticks=400,
        record=True,
        speed=0,
        pacing_ms=1,
        routing={
            "policy": policy,
            "fixed_tier": fixed_tier,
            "prior_p95_ms": PRIORS if priors is None else priors,
        },
    )


def _run(root: Path, config: MatchConfig) -> tuple[MatchRunner, ArtifactStore]:
    runner = MatchRunner(config, artifacts_root=root)
    runner.run()
    return runner, ArtifactStore(root, config.resolved_match_id())


def _rows(text: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def test_routing_rows_are_one_per_decision(tmp_path: Path) -> None:
    """라우팅 행 수는 결정 수와 같다 — `SKIPPED`도 행을 남긴다(§8.5)."""
    _runner, store = _run(tmp_path, _config())
    metrics = store.read_json("metrics.json")
    routing = store.read_json("metrics.json")["routing"]
    rows = store.read_routing()
    assert len(rows) == sum(metrics["decisions"].values())
    assert routing["schema"] == ROUTING_SCHEMA
    assert len(rows) == routing["decisions"] == routing["calls"]


def test_first_match_uses_both_tiers_with_measured_priors(tmp_path: Path) -> None:
    """사전을 재보정한 판에서는 평시 `fast`·모멘트 `deep`이 실제로 갈린다(§8.3)."""
    _runner, store = _run(tmp_path, _config())
    routing = store.read_json("metrics.json")["routing"]
    assert routing["model_tier_used"]["fast"] > 0
    assert routing["model_tier_used"]["deep"] > 0
    assert routing["model_tier_used"]["none"] == 0
    assert routing["reason"]["deep_urgency"] > 0
    assert routing["escalate_rate"] and routing["escalate_rate"] > 0
    assert set(routing["measured_p95_latency_ms"]) == {"fast", "deep"}


def test_routing_orders_and_credit_rows_join(tmp_path: Path) -> None:
    """부록 B의 조인 계약 — 명령 id가 실재하고, 부르지 않은 결정은 명령이 없고, 티어가 일치한다."""
    _runner, store = _run(tmp_path, _config())
    orders = store.read_orders()
    # 조인은 판정과 무관하다 — 거부된 명령도 `orders.jsonl`에 있고 라우팅 행이 그 id를 가리킨다.
    order_keys = {(row["tick"], row["order"]["side"], row["order"]["order_id"]) for row in orders}
    routing = store.read_routing()
    for row in routing:
        for order_id in row["order_ids"]:
            assert (row["tick"], row["side"], order_id) in order_keys
        if row["chosen_tier"] == "none":
            assert row["order_ids"] == []
        assert row["deadline_margin_ms"] == (
            row["deadline_ms"] - row["prior_p95_ms"] - row["safety_ms"]
        )
    by_decision = {(row["side"], row["decision_seq"]): row for row in routing}
    for side in ("BLUE", "RED"):
        for credit in _rows(store.read_credit(side)):
            route = by_decision[(side, int(credit["decision_seq"]))]
            assert route["chosen_tier"] == credit["tier"]
            assert route["deadline_margin_ms"] == credit["deadline_margin_ms"]


def test_decision_sequence_is_monotonic_per_seat(tmp_path: Path) -> None:
    """`decision_seq`는 `(side, seat_id)`별로 단조 증가한다(부록 B)."""
    _runner, store = _run(tmp_path, _config())
    last: dict[tuple[str, str], int] = {}
    for row in store.read_routing():
        key = (row["side"], row["seat_id"])
        assert row["decision_seq"] > last.get(key, -1)
        last[key] = row["decision_seq"]


def test_same_seed_reproduces_routing_and_credit(tmp_path: Path) -> None:
    """같은 설정·시드 두 판은 같은 라우팅 결정과 같은 신용 행을 낸다(지연은 측정값이라 뺀다)."""
    first, first_store = _run(tmp_path / "a", _config())
    second, second_store = _run(tmp_path / "b", _config())
    assert (
        first_store.read_json("metrics.json")["routing"]["digest"]
        == second_store.read_json("metrics.json")["routing"]["digest"]
    )
    for side in ("BLUE", "RED"):
        assert first_store.read_credit(side) == second_store.read_credit(side)
    first_keys = [
        (row["tick"], row["side"], row["decision_seq"], row["chosen_tier"], row["reason"])
        for row in first_store.read_routing()
    ]
    second_keys = [
        (row["tick"], row["side"], row["decision_seq"], row["chosen_tier"], row["reason"])
        for row in second_store.read_routing()
    ]
    assert first_keys == second_keys
    assert first.metrics()["routing"]["digest"] == second.metrics()["routing"]["digest"]


def test_fixed_deep_control_never_picks_fast(tmp_path: Path) -> None:
    """`fixed:deep` 대조군은 긴급도와 무관하게 `deep`만 쓴다(§13 P4-4 대조군)."""
    _runner, store = _run(
        tmp_path, _config(match_id="m-s7-fixed-deep", policy="fixed", fixed_tier="deep")
    )
    routing = store.read_json("metrics.json")["routing"]
    assert routing["model_tier_used"]["fast"] == 0
    assert routing["model_tier_used"]["deep"] == routing["calls"]
    assert set(routing["reason"]) == {"fixed"}
    assert routing["escalate_rate"] == 1.0


def test_no_tier_fits_calls_nothing_and_says_so(tmp_path: Path) -> None:
    """사전이 데드라인을 못 맞추면 모델을 부르지 않는다 — 타임아웃을 성과로 만들지 않는다."""
    _runner, store = _run(
        tmp_path,
        _config(match_id="m-s7-no-tier", priors={"fast": 1900, "deep": 1950}),
    )
    metrics = store.read_json("metrics.json")
    routing = metrics["routing"]
    assert routing["calls"] == 0
    assert routing["model_tier_used"]["none"] == routing["decisions"]
    assert routing["no_tier_fits_rate"] == 1.0
    assert set(routing["reason"]) == {"no_tier_fits"}
    assert all(row["order_ids"] == [] for row in store.read_routing())
    # 부대는 멈추지 않는다 — 건너뛴 결정도 결정론 폴백으로 지휘를 잇는다(§4.11).
    assert metrics["fallback"]["decisions"] > 0
    assert metrics["fallback"]["by_reason"].get("no_tier_fits", 0) > 0
    # 폴백 명령은 `order_validity`의 분자·분모에서 뺀다(§4.11, 모의 성공 금지) — 기록만 남는다.
    for side in ("BLUE", "RED"):
        block = metrics["orders_by_side"][side]
        assert block["fallback_orders"] > 0
        assert block["accepted"] == 0
        assert block["issued"] == 0
        assert block["order_validity"] == 1.0
    assert metrics["order_validity"] == 1.0


def test_manifest_and_metrics_carry_the_routing_contract(tmp_path: Path) -> None:
    """manifest·metrics가 정책·임계·사전의 출처를 남긴다 — 나중에 라우팅을 재현하는 근거다."""
    _runner, store = _run(tmp_path, _config())
    manifest = store.read_json("manifest.json")
    block = manifest["routing"]
    assert block["schema"] == ROUTING_SCHEMA
    assert block["enabled"] is True
    assert block["policy"] == "deadline_first"
    assert block["safety_ms"] == 250
    assert block["deep_min_urgency"] == 3
    assert block["escalate_after_timeouts"] == 2
    assert block["files"] == ["routing.jsonl"]
    assert block["seats"] and block["seats"][0]["seat_id"] == "BLUE:TOC-C2"
    assert block["seats"][0]["prior_p95_ms"] == PRIORS
    assert store.read_json("metrics.json")["routing"]["policy"] == "deadline_first"


def test_routing_disabled_keeps_the_old_tier_label(tmp_path: Path) -> None:
    """라우팅을 끈 매치는 `tier="fixed"`로 신용 행에 남고 `routing.jsonl`이 없다."""
    config = _config(match_id="m-s7-routing-off").model_copy(
        update={"routing": _config().routing.model_copy(update={"enabled": False})}
    )
    _runner, store = _run(tmp_path, config)
    assert store.read_routing() == ()
    assert not store.exists("routing.jsonl")
    credit = _rows(store.read_credit("BLUE"))
    assert {row["tier"] for row in credit} == {"fixed"}
    assert store.read_json("metrics.json")["routing"]["enabled"] is False


def test_digest_ignores_measured_fields() -> None:
    """라우팅 다이제스트는 결정 필드만 해시한다 — 지연·비용은 측정값이라 동일성 계약이 아니다."""
    from commandgrid.harness.routing import RouteInput

    base = dict(
        match_id=MATCH_ID,
        side="BLUE",
        seat_id="BLUE:TOC-C2",
        role="COMMANDER",
        decision_seq=0,
        tick=50,
        chosen_tier="fast",
        reason="fast_prior_fits",
        deadline_ms=2000,
        timeout_ms=2000,
        deadline_margin_ms=550,
        urgency=0,
        urgency_terms=(),
        prior_p95_ms=1200,
        safety_ms=250,
        fallback_tier="deep",
        escalated=False,
        policy="deadline_first",
        outcome="OK",
        orders=1,
        accepted=1,
        dropped=0,
        retries=0,
        adapter_latency_ms=0,
        cost_usd_micro=0,
    )
    slow = RoutingLedger(MATCH_ID)
    slow.record(RouteInput(**base))  # type: ignore[arg-type]
    fast = RoutingLedger(MATCH_ID)
    fast.record(RouteInput(**{**base, "adapter_latency_ms": 900, "cost_usd_micro": 1234}))  # type: ignore[arg-type]
    assert slow.decision_digest() == fast.decision_digest()
    assert slow.jsonl() != fast.jsonl()
