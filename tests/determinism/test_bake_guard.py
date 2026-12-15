"""bake 가드 — I-11: 핫패스는 카탈로그를 조회하지 않는다.

리뷰로는 "조회하지 않는다"를 지킬 수 없다. 이 테스트는 `OntologyCatalog`의 **조회 메서드를 전부
예외로 바꾼 채** 1,000틱과 명령 판정 200건을 완주한다. 하나라도 카탈로그를 만지면 그 자리에서
`AssertionError`가 나고, 같은 시드의 기준 실행과 해시가 같은지도 함께 확인한다(가드가 세계를
바꾸지 않았다는 증거).

봉인은 **세계를 만든 뒤**에 건다 — 세계 생성(시나리오 로드)이 곧 유일한 bake 지점이기 때문이다.

봉인(`seal`)이 "조회하면 즉시 실패"라면, 계측(`instrument`)은 **세고 나서 판정**한다(§5.5). 둘을
같이 두는 이유: 봉인은 첫 위반에서 멈춰 **어느 경로가 처음 깨졌는지**를 보여 주고, 계측은 실행을
끝까지 돌려 **전체 경로의 조회 수를 숫자로** 남긴다. 계측기가 꺼져서 0이 나오는 일이 없도록
계측기 자체를 검증하는 테스트도 함께 둔다.
"""

from __future__ import annotations

from typing import Any

import pytest

from commandgrid.agents import RuleBotAdapter
from commandgrid.core import orders as core_orders
from commandgrid.core import world as core_world
from commandgrid.core.bake import BakedOntology
from commandgrid.core.ontology import OntologyCatalog
from commandgrid.core.orders import validate_order
from commandgrid.core.snapshot import build_snapshot
from commandgrid.core.tick import run_ticks
from commandgrid.core.world import WorldState
from commandgrid.harness.router import order_context
from commandgrid.scenarios import build_beachhead_scenario

#: 카탈로그의 **조회 경로 전부**. 하나라도 호출되면 I-11 위반이다.
QUERY_METHODS: tuple[str, ...] = (
    "unit_type",
    "weapon",
    "capability",
    "has_capability",
    "weapon_for",
    "terrain_modifier",
    "range_for",
    "ammo_cost_for",
    "damage_for",
    "effectiveness_for",
    "base_power",
    "speed",
    "sensor_range",
    "naval_weapon",
    "naval_range",
    "naval_damage",
    "order_kinds_for",
    "relations",
    "canonical_json",
    "catalog_hash",
    "brief",
)


def _deny(name: str) -> Any:
    def _raise(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"hot path queried OntologyCatalog.{name} (I-11 violation)")

    return _raise


def _forbid(name: str) -> Any:
    def _raise(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError(f"hot path re-ran {name} (I-11·R-17 violation)")

    return _raise


def seal(monkeypatch: pytest.MonkeyPatch) -> None:
    """카탈로그 조회 메서드와 bake 진입점을 봉인한다. 이미 컴파일된 테이블만 남는다."""
    for name in QUERY_METHODS:
        monkeypatch.setattr(OntologyCatalog, name, _deny(name))
    # world/orders는 `bake`를 이름으로 들고 있으므로 그 이름을 바꿔 끼운다.
    monkeypatch.setattr("commandgrid.core.world.bake", _forbid("bake"))
    monkeypatch.setattr("commandgrid.core.orders.bake", _forbid("bake"))


def _bots() -> dict[str, RuleBotAdapter]:
    return {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}


def _run(world: WorldState, ticks: int) -> WorldState:
    final, _ = run_ticks(world, _bots(), ticks)
    return final


@pytest.mark.determinism
def test_hot_path_completes_1000_ticks_with_a_sealed_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """1,000틱 완주 — `step()`·관측·판정이 카탈로그 없이 돈다(I-11)."""
    world = build_beachhead_scenario(seed=7)
    seal(monkeypatch)
    final = _run(world, 1_000)
    assert final.tick == 1_000
    assert final.phase != "ENDED"


@pytest.mark.determinism
def test_sealed_run_matches_the_baseline_state_hash(monkeypatch: pytest.MonkeyPatch) -> None:
    """가드는 세계를 바꾸지 않는다 — 봉인 실행과 일반 실행의 해시가 같다."""
    baseline = _run(build_beachhead_scenario(seed=7), 1_000)
    world = build_beachhead_scenario(seed=7)
    seal(monkeypatch)
    sealed = _run(world, 1_000)
    assert sealed.state_hash() == baseline.state_hash()


@pytest.mark.determinism
def test_validation_path_completes_200_orders_with_a_sealed_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """명령 판정 200건 — `validate_order`도 카탈로그를 보지 않는다(사거리·능력은 bake 테이블)."""
    world = build_beachhead_scenario(seed=7)
    seal(monkeypatch)
    bot = RuleBotAdapter("BLUE")
    checked = 0
    for tick in range(40):
        world = world.model_copy(update={"tick": tick})
        for role in ("COMMANDER", "BATTALION"):
            snapshot = build_snapshot(world, "BLUE", role, formation_id="BLU-FMN-01")
            for order in bot.observe(snapshot):
                verdict = validate_order(order_context(world, "BLUE"), order)
                assert verdict.status in ("ACCEPT", "REJECT")
                checked += 1
    assert checked >= 200, checked


@pytest.mark.determinism
def test_context_baked_is_a_baked_ontology(monkeypatch: pytest.MonkeyPatch) -> None:
    """판정 컨텍스트는 컴파일된 테이블을 들고 다닌다 — 매 틱 다시 bake하지 않는다."""
    world = build_beachhead_scenario(seed=7)
    seal(monkeypatch)
    ctx = order_context(world, "BLUE")
    assert isinstance(ctx.baked, BakedOntology)
    assert ctx.baked is world.baked  # 메모이즈된 같은 객체


@pytest.mark.determinism
def test_snapshot_path_carries_only_the_baked_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    """관측은 bake 테이블을 어댑터에 넘기고, payload에는 온톨로지 본문을 싣지 않는다."""
    world = build_beachhead_scenario(seed=7)
    seal(monkeypatch)
    for side in ("BLUE", "RED"):
        for role in ("COMMANDER", "BATTALION", "SORTIE"):
            snapshot = build_snapshot(world, side, role)
            assert snapshot.baked is not None
            assert "cg-ontology" not in snapshot.payload()
            assert snapshot.digest() == build_snapshot(world, side, role).digest()


@pytest.mark.determinism
def test_baked_tables_are_not_part_of_the_state(sealed_world: WorldState) -> None:
    """bake 테이블은 상태가 아니다 — 직렬화·해시 입력에 들어가지 않는다."""
    dumped = sealed_world.model_dump(mode="json")
    assert "baked" not in dumped
    assert "ontology" in dumped  # 카탈로그 본문은 상태에 남는다(리플레이 원문)
    payload = sealed_world.hash_payload()
    assert "ontology" not in payload
    assert "bake_hash" in payload and "ontology_hash" in payload


@pytest.fixture
def sealed_world() -> WorldState:
    return build_beachhead_scenario(seed=7)


def _counted(name: str, original: Any, calls: dict[str, int]) -> Any:
    def _call(*args: Any, **kwargs: Any) -> Any:
        calls[name] = calls.get(name, 0) + 1
        return original(*args, **kwargs)

    return _call


def instrument(monkeypatch: pytest.MonkeyPatch, calls: dict[str, int]) -> None:
    """조회 경로와 bake 진입점을 **세는** 래퍼로 바꾼다(§5.5 계측 래퍼).

    봉인과 달리 원래 동작을 그대로 호출하므로 실행은 끝까지 돌고, 판정은 사후에 카운터로 한다.
    """
    for name in QUERY_METHODS:
        original = getattr(OntologyCatalog, name)
        wrapped = _counted(f"OntologyCatalog.{name}", original, calls)
        monkeypatch.setattr(OntologyCatalog, name, wrapped)
    for module, label in ((core_world, "core.world.bake"), (core_orders, "core.orders.bake")):
        monkeypatch.setattr(module, "bake", _counted(label, module.bake, calls))


@pytest.mark.determinism
def test_hot_path_lookup_counter_is_zero(monkeypatch: pytest.MonkeyPatch) -> None:
    """1,000틱·판정 200건·관측 전 경로에서 카탈로그 조회와 재-bake가 0회(§5.5)."""
    world = build_beachhead_scenario(seed=7)
    calls: dict[str, int] = {}
    instrument(monkeypatch, calls)

    final = _run(world, 1_000)
    assert final.tick == 1_000
    assert final.phase != "ENDED"

    bot = RuleBotAdapter("BLUE")
    checked = 0
    for tick in range(40):
        tick_world = world.model_copy(update={"tick": tick})
        for side in ("BLUE", "RED"):
            for role in ("COMMANDER", "BATTALION", "SORTIE"):
                build_snapshot(tick_world, side, role)
        for role in ("COMMANDER", "BATTALION"):
            snapshot = build_snapshot(tick_world, "BLUE", role, formation_id="BLU-FMN-01")
            for order in bot.observe(snapshot):
                verdict = validate_order(order_context(tick_world, "BLUE"), order)
                assert verdict.status in ("ACCEPT", "REJECT")
                checked += 1
    assert checked >= 200, checked
    assert calls == {}, calls


@pytest.mark.determinism
def test_counter_sees_a_real_lookup_and_a_rebake(monkeypatch: pytest.MonkeyPatch) -> None:
    """계측기가 실제로 잡는다 — 0이 '계측이 꺼져서 0'이면 안 된다(§6.3 모의 성공 금지)."""
    world = build_beachhead_scenario(seed=7)
    calls: dict[str, int] = {}
    instrument(monkeypatch, calls)
    assert calls == {}

    world.ontology.sensor_range("ARMOR")
    core_world.bake(world.ontology)

    assert calls["OntologyCatalog.sensor_range"] == 1
    assert calls["core.world.bake"] == 1
