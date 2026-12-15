"""단위: 어댑터 선택자 — `rulebot`·`PROVIDER:MODEL`·`@BASE_URL`, 환경변수 해석, 설정 적용.

키·URL은 코드에 없다(N-13). 선택자는 **이름**만 고르고, 값은 환경변수에서 온다.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from commandgrid.harness.runner import (
    AgentSpec,
    MatchConfig,
    MatchConfigError,
    apply_agent_selectors,
    build_agent,
    merge_agent_spec,
    parse_agent_selector,
)


def test_rulebot_selector() -> None:
    assert parse_agent_selector("rulebot") == AgentSpec(adapter="rulebot")


def test_provider_selector_picks_env_names_only() -> None:
    spec = parse_agent_selector("deepseek:deepseek-chat")
    assert spec.adapter == "llm"
    assert spec.model == "deepseek-chat"
    assert spec.base_url is None
    assert spec.base_url_env == "CG_DEEPSEEK_BASE_URL"
    assert spec.api_key_env == "CG_DEEPSEEK_API_KEY"


def test_explicit_base_url_wins_over_env() -> None:
    spec = parse_agent_selector("ollama:qwen3:8b@http://127.0.0.1:11434/v1")
    assert spec.model == "qwen3:8b"  # 모델 이름의 ':'는 보존된다
    assert spec.base_url == "http://127.0.0.1:11434/v1"
    assert spec.base_url_env is None
    assert spec.api_key_env is None


def test_unknown_provider_gets_generic_env_names() -> None:
    spec = parse_agent_selector("acme:model-x")
    assert spec.base_url_env == "CG_ACME_BASE_URL"
    assert spec.api_key_env == "CG_ACME_API_KEY"


@pytest.mark.parametrize("text", ["", "gpt-4o-mini", "openai:", ":model", "@http://x/v1"])
def test_bad_selectors_are_rejected(text: str) -> None:
    with pytest.raises(ValueError):
        parse_agent_selector(text)


def test_merge_keeps_cadence_and_drops_stale_env() -> None:
    current = AgentSpec(
        adapter="llm", model="old", base_url_env="CG_OLD_BASE_URL", cadence_ticks=90
    )
    merged = merge_agent_spec(current, "openai:gpt-4o-mini@http://127.0.0.1:8000/v1")
    assert merged.model == "gpt-4o-mini"
    assert merged.cadence_ticks == 90
    assert merged.base_url == "http://127.0.0.1:8000/v1"
    assert merged.base_url_env is None


def test_apply_selectors_replaces_both_roles() -> None:
    config = apply_agent_selectors(MatchConfig(), blue="openai:gpt-4o-mini", red="rulebot")
    assert config.sides["BLUE"].commander.adapter == "llm"
    assert config.sides["BLUE"].battalion.model == "gpt-4o-mini"
    assert config.sides["RED"].commander.adapter == "rulebot"


def test_build_agent_reads_key_from_named_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CG_TEST_API_KEY", "secret-value")
    monkeypatch.setenv("CG_TEST_BASE_URL", "http://127.0.0.1:9999/v1")
    spec = AgentSpec(
        adapter="llm",
        model="test-model",
        base_url_env="CG_TEST_BASE_URL",
        api_key_env="CG_TEST_API_KEY",
    )
    agent = build_agent("BLUE", spec, role="BATTALION")
    descriptor = agent.describe()
    assert descriptor.kind == "LLM"
    assert descriptor.model == "test-model"
    assert descriptor.endpoint_host == "127.0.0.1"
    assert descriptor.max_latency_ms == 1500  # 부대장 데드라인(SPEC §3.6)


def test_build_agent_without_key_explains_which_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """기본 OpenAI 엔드포인트를 쓰면서 키가 없으면 어떤 환경변수가 비었는지 알려 준다."""
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    spec = AgentSpec(adapter="llm", model="gpt-4o-mini")
    with pytest.raises(MatchConfigError, match="OPENAI_API_KEY"):
        build_agent("BLUE", spec, role="COMMANDER")


def test_build_agent_custom_endpoint_needs_no_key() -> None:
    spec = AgentSpec(adapter="llm", model="m", base_url="http://127.0.0.1:8000/v1")
    agent = build_agent("RED", spec, role="COMMANDER")
    assert agent.describe().max_latency_ms == 4000


def test_build_agent_custom_endpoint_from_env_needs_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CG_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.delenv("CG_LOCAL_API_KEY", raising=False)
    spec = AgentSpec(adapter="llm", model="qwen3", base_url_env="CG_LOCAL_BASE_URL")
    agent = build_agent("BLUE", spec, role="BATTALION")
    assert agent.describe().endpoint_host == "127.0.0.1"


def test_match_config_from_toml_accepts_llm_side(tmp_path: Path) -> None:
    path = tmp_path / "match.toml"
    path.write_text(
        """
[match]
scenario = "sc-east-coast-01"
seed = 3

[side.blue]
commander = { adapter = "llm", model = "muse", base_url_env = "CG_B_URL", cadence_ticks = 150 }
battalion = { adapter = "llm", model = "deepseek", base_url_env = "CG_B_URL" }

[side.red]
commander = { adapter = "rulebot" }
battalion = { adapter = "rulebot" }

[budget]
price_usd_milli_per_1k_in = 150
price_usd_milli_per_1k_out = 600
price_usd_milli_per_1k_in_cached = 75
""",
        encoding="utf-8",
    )
    config = MatchConfig.from_toml(path)
    assert config.sides["BLUE"].battalion.model == "deepseek"
    assert config.sides["BLUE"].commander.cadence_ticks == 150
    assert config.budget.price().usd_milli_per_1k_in_cached == 75
