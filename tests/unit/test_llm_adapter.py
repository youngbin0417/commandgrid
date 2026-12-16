"""단위: LLM 어댑터 — 로컬 스텁 서버와 **실제 `AsyncOpenAI` 왕복**.

prefix 고정, 사용량(캐시 히트 포함), 재시도, 타임아웃, JSON 복구를 확인한다.

스텁은 루프백 HTTP만 쓴다(외부 네트워크 없음, N-14). 여기서 확인하는 것은 **연동(T0)**이지
모델 성능이 아니다(§6.3).
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from pydantic import ValidationError

from commandgrid.agents.llm import (
    ORDER_SCHEMA_HINT,
    LLMSettings,
    LLMTimeoutError,
    OpenAICompatibleAdapter,
    build_static_prefix,
    endpoint_host,
    extract_items,
    parse_orders,
)
from commandgrid.core.orders import (
    AttackOrder,
    DefendOrder,
    HoldOrder,
    JamOrder,
    MoveOrder,
    NavalGunfireOrder,
    OrderBase,
    ReconOrder,
    ResupplyOrder,
    SortieOrder,
    SupportFireOrder,
    WithdrawOrder,
)
from commandgrid.core.snapshot import FogOfWarSnapshot, build_snapshot
from commandgrid.scenarios import DEFAULT_CATALOG
from conftest import StubOpenAI, chat_completion


def _snapshot(world: Any, *, role: str = "BATTALION", side: str = "BLUE") -> FogOfWarSnapshot:
    return build_snapshot(world, side, role, formation_id="BLU-FMN-01")  # type: ignore[arg-type]


def _adapter(stub: StubOpenAI, *, role: str = "BATTALION", timeout_ms: int = 2000) -> Any:
    settings = LLMSettings(model="stub-model", base_url=stub.url, timeout_ms=timeout_ms)
    return OpenAICompatibleAdapter(
        settings,
        side="BLUE",
        role=role,
        api_key="stub-key",
        agent_id="llm-blue-test",  # type: ignore[arg-type]
    )


def _orders_body(*orders: dict[str, Any]) -> dict[str, Any]:
    return chat_completion(json.dumps({"orders": list(orders)}))


def test_adapter_parses_orders_and_reports_usage(world: Any, openai_stub: StubOpenAI) -> None:
    openai_stub.queue(
        _orders_body(
            {"kind": "hold", "unit_id": "BLU-INF-101"},
            {"kind": "move", "unit_id": "BLU-INF-102", "to": {"x": 9, "y": 8}},
        )
    )
    adapter = _adapter(openai_stub)
    snapshot = _snapshot(world)

    orders = asyncio.run(adapter.observe(snapshot))

    assert [order.kind for order in orders] == ["hold", "move"]
    assert all(order.side == "BLUE" and order.issuer == "BATTALION" for order in orders)
    assert all(order.issued_at_tick == snapshot.tick for order in orders)
    assert orders[0].formation_id == "BLU-FMN-01"
    assert isinstance(orders[1], MoveOrder)
    usage = adapter.take_usage()
    assert usage is not None
    assert (usage.tokens_in, usage.tokens_out, usage.cached_tokens_in) == (1200, 80, 1024)
    assert usage.orders_dropped == 0
    assert usage.retries == 0
    assert adapter.take_usage() is None  # 한 번 읽으면 비운다


def test_request_shape_is_openai_compatible(world: Any, openai_stub: StubOpenAI) -> None:
    openai_stub.queue(_orders_body())
    adapter = _adapter(openai_stub, role="COMMANDER")
    asyncio.run(adapter.observe(_snapshot(world, role="COMMANDER")))

    request = openai_stub.requests[0]
    assert request["model"] == "stub-model"
    assert request["response_format"] == {"type": "json_object"}
    assert request["messages"][0]["role"] == "system"
    assert request["messages"][1]["role"] == "user"
    # 동적 suffix는 snapshot.payload() 하나뿐이다(§3.7).
    payload = json.loads(request["messages"][1]["content"])
    assert payload["side"] == "BLUE"
    assert "snapshot_id" not in payload


def test_extra_body_fields_are_sent_with_the_request(world: Any, openai_stub: StubOpenAI) -> None:
    """배포 설정이 엔드포인트 전용 필드를 더할 수 있다(D-4) — 모델이 기본으로 켜 두는
    추론(reasoning)을 끄는 것이 그 예이고, 코드에는 그 이름이 없다."""
    openai_stub.queue(_orders_body())
    settings = LLMSettings(
        model="stub-model",
        base_url=openai_stub.url,
        timeout_ms=2000,
        extra_body={"thinking": {"type": "disabled"}},
    )
    adapter = OpenAICompatibleAdapter(
        settings,
        side="BLUE",
        role="BATTALION",
        api_key="stub-key",
        agent_id="llm-blue-test",  # type: ignore[arg-type]
    )

    asyncio.run(adapter.observe(_snapshot(world)))

    assert openai_stub.requests[0]["thinking"] == {"type": "disabled"}
    # 계약 필드는 그대로다 — extra_body가 호출 형태를 덮지 않는다.
    assert openai_stub.requests[0]["model"] == "stub-model"
    assert openai_stub.requests[0]["response_format"] == {"type": "json_object"}


def test_extra_body_cannot_override_the_contract_fields() -> None:
    with pytest.raises(ValidationError) as caught:
        LLMSettings(model="stub-model", extra_body={"max_tokens": 4096})
    assert "max_tokens" in str(caught.value)


def test_prefix_is_byte_identical_between_observations(world: Any, openai_stub: StubOpenAI) -> None:
    adapter = _adapter(openai_stub)
    first = _snapshot(world)
    second = build_snapshot(
        world.model_copy(update={"tick": 120}), "BLUE", "BATTALION", formation_id="BLU-FMN-01"
    )

    assert adapter.static_prefix(first) == adapter.static_prefix(second)

    asyncio.run(adapter.observe(first))
    asyncio.run(adapter.observe(second))
    system_messages = [request["messages"][0]["content"] for request in openai_stub.requests]
    user_messages = [request["messages"][1]["content"] for request in openai_stub.requests]
    assert system_messages[0] == system_messages[1]
    assert user_messages[0] != user_messages[1]  # 동적 부분만 바뀐다


def test_static_prefix_differs_by_role_and_side() -> None:
    battalion = build_static_prefix(side="BLUE", role="BATTALION", max_orders=8)
    commander = build_static_prefix(side="BLUE", role="COMMANDER", max_orders=3)
    red = build_static_prefix(side="RED", role="BATTALION", max_orders=8)
    assert battalion != commander
    assert battalion != red
    assert "BATTALION COMMANDER" in battalion
    assert "at most 8 orders" in battalion.lower()


def test_schema_violation_retries_once_with_error(world: Any, openai_stub: StubOpenAI) -> None:
    openai_stub.queue(chat_completion('{"orders": [{"kind": "teleport"}]}'))
    openai_stub.queue(_orders_body({"kind": "hold", "unit_id": "BLU-INF-101"}))
    adapter = _adapter(openai_stub)

    orders = asyncio.run(adapter.observe(_snapshot(world)))

    assert [order.kind for order in orders] == ["hold"]
    assert len(openai_stub.requests) == 2
    repair = openai_stub.requests[1]["messages"]
    assert repair[-2]["role"] == "assistant"
    assert repair[-1]["role"] == "user"
    assert "rejected" in repair[-1]["content"]
    usage = adapter.take_usage()
    assert usage is not None and usage.retries == 1 and usage.orders_dropped == 0


def test_two_schema_violations_drop_the_observation(world: Any, openai_stub: StubOpenAI) -> None:
    openai_stub.queue(chat_completion("I would move the infantry north."))
    openai_stub.queue(chat_completion('{"orders": [{"kind": "move"}]}'))
    adapter = _adapter(openai_stub)

    orders = asyncio.run(adapter.observe(_snapshot(world)))

    assert orders == []
    assert len(openai_stub.requests) == 2
    usage = adapter.take_usage()
    assert usage is not None
    assert usage.orders_dropped >= 1  # 폐기는 order_validity에 계상된다(§6.3)
    assert usage.retries == 1


def test_timeout_raises_timeout_error(world: Any, openai_stub: StubOpenAI) -> None:
    openai_stub.queue(_orders_body(), delay_s=1.5)
    adapter = _adapter(openai_stub, timeout_ms=300)

    with pytest.raises((LLMTimeoutError, TimeoutError)):
        asyncio.run(adapter.observe(_snapshot(world)))


def test_fenced_json_object_is_repaired(world: Any, openai_stub: StubOpenAI) -> None:
    openai_stub.queue(
        chat_completion('```json\n{"orders":[{"kind":"hold","unit_id":"BLU-INF-101"}]}\n```')
    )
    adapter = _adapter(openai_stub)

    orders = asyncio.run(adapter.observe(_snapshot(world)))

    assert [order.kind for order in orders] == ["hold"]
    assert len(openai_stub.requests) == 1


def test_missing_cache_details_report_zero(world: Any, openai_stub: StubOpenAI) -> None:
    openai_stub.queue(chat_completion('{"orders": []}', cached_tokens=None))
    adapter = _adapter(openai_stub)

    asyncio.run(adapter.observe(_snapshot(world)))

    usage = adapter.take_usage()
    assert usage is not None
    assert usage.cached_tokens_in == 0
    assert usage.tokens_in == 1200


def test_adapter_rejects_snapshot_of_other_side(world: Any, openai_stub: StubOpenAI) -> None:
    adapter = _adapter(openai_stub)
    with pytest.raises(ValueError):
        asyncio.run(adapter.observe(_snapshot(world, side="RED")))


def test_descriptor_keeps_host_only(openai_stub: StubOpenAI) -> None:
    adapter = _adapter(openai_stub)
    descriptor = adapter.describe()
    assert descriptor.kind == "LLM"
    assert descriptor.model == "stub-model"
    assert descriptor.endpoint_host == "127.0.0.1"
    assert "/" not in (descriptor.endpoint_host or "")


def test_endpoint_host_strips_scheme_path_and_port() -> None:
    assert endpoint_host("http://127.0.0.1:8000/v1/chat") == "127.0.0.1"
    assert endpoint_host("https://api.example.com/v1") == "api.example.com"
    assert endpoint_host(None) is None


def test_orders_over_max_are_dropped(world: Any) -> None:
    snapshot = _snapshot(world, role="COMMANDER")
    items = [{"kind": "hold", "unit_id": f"BLU-INF-10{n}"} for n in range(1, 6)]
    orders, problems = parse_orders(
        json.dumps({"orders": items}), snapshot=snapshot, role="COMMANDER"
    )

    assert len(orders) == 3
    assert problems == ["over max_orders(3)", "over max_orders(3)"]


def test_extract_items_reads_bare_array_and_rejects_prose() -> None:
    items, problem = extract_items('[{"kind": "hold"}]')
    assert items == [{"kind": "hold"}] and problem is None
    assert extract_items("no json here") == (None, "no JSON object in response")
    items, problem = extract_items('Sure {"orders": []} done')
    assert items == [] and problem is None


def test_invalid_order_does_not_block_others(world: Any) -> None:
    snapshot = _snapshot(world)
    text = json.dumps(
        {
            "orders": [
                {"kind": "hold", "unit_id": "BLU-INF-101"},
                {"kind": "hold", "unit_id": "NOWHERE-999"},
                {"kind": "move", "unit_id": "BLU-INF-102", "to": {"x": 200, "y": 3}},
            ]
        }
    )
    orders, problems = parse_orders(text, snapshot=snapshot, role="BATTALION")
    assert [order.kind for order in orders] == ["hold"]
    assert len(problems) == 2


def test_envelope_fields_from_model_are_ignored(world: Any) -> None:
    snapshot = _snapshot(world)
    text = json.dumps(
        {
            "orders": [
                {
                    "kind": "hold",
                    "unit_id": "BLU-INF-101",
                    "order_id": "ord-hijacked",
                    "issued_at_tick": 1,
                    "expires_at_tick": 2,
                    "priority": 0,
                    "side": "RED",
                }
            ]
        }
    )
    orders, problems = parse_orders(text, snapshot=snapshot, role="BATTALION")
    assert problems == []
    assert orders[0].order_id.startswith(f"ord-{snapshot.tick:06d}-")
    assert orders[0].priority == 1


def test_schema_hint_covers_every_order_kind() -> None:
    """프롬프트의 압축 스키마가 코드와 어긋나면 여기서 깨진다."""
    declared = {
        "move": MoveOrder,
        "attack": AttackOrder,
        "defend": DefendOrder,
        "support_fire": SupportFireOrder,
        "resupply": ResupplyOrder,
        "recon": ReconOrder,
        "jam": JamOrder,
        "withdraw": WithdrawOrder,
        "hold": HoldOrder,
        "sortie": SortieOrder,
        "naval_gunfire": NavalGunfireOrder,
    }
    base_fields = set(OrderBase.model_fields)
    lines = {line.split()[0]: line for line in ORDER_SCHEMA_HINT.splitlines() if line.strip()}
    assert set(lines) == set(declared)
    for kind, model in declared.items():
        own = [
            name
            for name, field in model.model_fields.items()
            if name not in base_fields and name != "kind" and field.is_required()
        ]
        assert own, kind
        for name in own:
            assert name in lines[kind], f"{kind}: {name} missing from schema hint"


def test_static_prefix_carries_the_ontology_summary() -> None:
    """온톨로지 요약이 정적 prefix에 있다 — 모델이 무효 명령을 덜 낸다(§3.7)."""
    prefix = build_static_prefix(
        side="BLUE", role="BATTALION", max_orders=8, ontology=DEFAULT_CATALOG
    )
    assert "@@ONTOLOGY@@" not in prefix
    assert "ONTOLOGY" in prefix
    assert f"CATALOG {DEFAULT_CATALOG.catalog_id}" in prefix
    assert "ARTILLERY: indirect 8" in prefix
    assert "JAMMING(6)" in prefix
    assert "MSR_REPAIR" in prefix
    assert "WRONG_PLATFORM" in prefix


def test_static_prefix_without_ontology_says_so() -> None:
    prefix = build_static_prefix(side="BLUE", role="BATTALION", max_orders=8)
    assert "@@ONTOLOGY@@" not in prefix
    assert "CATALOG unavailable" in prefix


def test_prefix_ontology_summary_is_byte_identical_across_ticks(
    world: Any, openai_stub: StubOpenAI
) -> None:
    """경기 내 불변 — 틱이 바뀌어도 온톨로지 요약이 같은 바이트여야 캐시가 히트한다."""
    adapter = _adapter(openai_stub)
    first = _snapshot(world)
    later = build_snapshot(
        world.model_copy(update={"tick": 1500}),
        "BLUE",
        "BATTALION",
        formation_id="BLU-FMN-01",
    )
    assert adapter.static_prefix(first) == adapter.static_prefix(later)
    assert "CATALOG" in adapter.static_prefix(first)


def test_different_catalog_changes_prefix_and_cache_key(
    world: Any, openai_stub: StubOpenAI
) -> None:
    adapter = _adapter(openai_stub)
    changed_catalog = DEFAULT_CATALOG.model_copy(
        update={
            "unit_types": tuple(
                unit.model_copy(update={"base_power": unit.base_power + 1})
                if unit.unit_type == "ARMOR"
                else unit
                for unit in DEFAULT_CATALOG.unit_types
            )
        }
    )
    changed_world = world.model_copy(update={"ontology": changed_catalog})
    changed = build_snapshot(changed_world, "BLUE", "BATTALION", formation_id="BLU-FMN-01")
    original = _snapshot(world)
    assert changed.static_context_id != original.static_context_id
    assert adapter.static_prefix(changed) != adapter.static_prefix(original)
