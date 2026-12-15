"""단위: 어댑터 선택자 — `rulebot`·`llm[:MODEL][@BASE_URL]`, 환경변수 해석, 설정 적용.

선택자는 **제공자 이름을 받지 않는다**(D-4). `llm`은 "OpenAI 호환 엔드포인트"라는 뜻이고,
엔드포인트·키·모델은 환경변수(`CG_LLM_*`, 진영별 `CG_BLUE_LLM_*`/`CG_RED_LLM_*`)나 설정에서
온다. 키·URL 값은 코드·리포트에 남지 않는다(N-13).
"""

from __future__ import annotations

import os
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

ENV_NAMES = (
    "CG_LLM_BASE_URL",
    "CG_LLM_API_KEY",
    "CG_LLM_MODEL",
    "CG_BLUE_LLM_BASE_URL",
    "CG_BLUE_LLM_API_KEY",
    "CG_BLUE_LLM_MODEL",
    "CG_RED_LLM_BASE_URL",
    "CG_RED_LLM_API_KEY",
    "CG_RED_LLM_MODEL",
    "OPENAI_BASE_URL",
    "OPENAI_API_KEY",
)


@pytest.fixture(autouse=True)
def clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """호스트 환경의 키·URL이 테스트로 새지 않게 전부 지운다."""
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def test_rulebot_selector() -> None:
    assert parse_agent_selector("rulebot") == AgentSpec(adapter="rulebot")


def test_llm_selector_takes_model_from_environment() -> None:
    spec = parse_agent_selector("llm")
    assert spec.adapter == "llm"
    assert spec.model is None
    assert spec.base_url is None
    assert spec.base_url_env is None


def test_llm_selector_with_model() -> None:
    spec = parse_agent_selector("llm:my-model")
    assert spec.adapter == "llm"
    assert spec.model == "my-model"
    assert spec.base_url is None


def test_llm_selector_with_explicit_endpoint() -> None:
    spec = parse_agent_selector("llm:qwen3:8b@http://127.0.0.1:11434/v1")
    assert spec.model == "qwen3:8b"  # 모델 이름의 ':'는 보존된다
    assert spec.base_url == "http://127.0.0.1:11434/v1"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "some-model",
        "provider:model-a",
        "vendor:model-b",
        "LLM:",
        "@http://127.0.0.1:8000/v1",
    ],
)
def test_bad_selectors_are_rejected(text: str) -> None:
    """제공자 이름이 박힌 선택자는 거부한다 — 엔드포인트는 설정이 고른다(D-4)."""
    with pytest.raises(ValueError, match="selector"):
        parse_agent_selector(text)


def test_merge_keeps_cadence_and_drops_stale_env() -> None:
    current = AgentSpec(
        adapter="llm", model="old", base_url_env="CG_OLD_BASE_URL", cadence_ticks=90
    )
    merged = merge_agent_spec(current, "llm:new-model@http://127.0.0.1:8000/v1")
    assert merged.model == "new-model"
    assert merged.cadence_ticks == 90
    assert merged.base_url == "http://127.0.0.1:8000/v1"
    assert merged.base_url_env is None


def test_merge_rulebot_keeps_cadence_only() -> None:
    current = AgentSpec(adapter="llm", model="m", cadence_ticks=45)
    merged = merge_agent_spec(current, "rulebot")
    assert merged == AgentSpec(adapter="rulebot", cadence_ticks=45)


def test_apply_selectors_replaces_both_roles() -> None:
    config = apply_agent_selectors(MatchConfig(), blue="llm:my-model", red="rulebot")
    assert config.sides["BLUE"].commander.adapter == "llm"
    assert config.sides["BLUE"].battalion.model == "my-model"
    assert config.sides["RED"].commander.adapter == "rulebot"


def test_build_agent_reads_endpoint_and_key_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CG_LLM_BASE_URL", "http://127.0.0.1:9999/v1")
    monkeypatch.setenv("CG_LLM_API_KEY", "secret-value")
    monkeypatch.setenv("CG_LLM_MODEL", "env-model")
    agent = build_agent("BLUE", parse_agent_selector("llm"), role="BATTALION")
    descriptor = agent.describe()
    assert descriptor.kind == "LLM"
    assert descriptor.model == "env-model"
    assert descriptor.endpoint_host == "127.0.0.1"
    assert descriptor.max_latency_ms == 1500  # 부대장 데드라인(SPEC §3.6)


def test_side_env_wins_over_shared_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CG_LLM_BASE_URL", "http://127.0.0.1:1111/v1")
    monkeypatch.setenv("CG_LLM_MODEL", "shared-model")
    monkeypatch.setenv("CG_BLUE_LLM_BASE_URL", "http://127.0.0.1:2222/v1")
    monkeypatch.setenv("CG_BLUE_LLM_MODEL", "blue-model")
    blue = build_agent("BLUE", parse_agent_selector("llm"), role="COMMANDER")
    red = build_agent("RED", parse_agent_selector("llm"), role="COMMANDER")
    assert blue.describe().model == "blue-model"
    assert red.describe().model == "shared-model"


def test_build_agent_reads_named_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CG_TEST_API_KEY", "secret-value")
    monkeypatch.setenv("CG_TEST_BASE_URL", "http://127.0.0.1:9999/v1")
    spec = AgentSpec(
        adapter="llm",
        model="test-model",
        base_url_env="CG_TEST_BASE_URL",
        api_key_env="CG_TEST_API_KEY",
    )
    agent = build_agent("BLUE", spec, role="BATTALION")
    assert agent.describe().endpoint_host == "127.0.0.1"


def test_build_agent_without_key_explains_which_env() -> None:
    """기본 엔드포인트를 쓰면서 키가 없으면 어떤 환경변수 **이름**을 채워야 하는지 알려 준다."""
    spec = AgentSpec(adapter="llm", model="my-model")
    with pytest.raises(MatchConfigError, match="CG_LLM_API_KEY"):
        build_agent("BLUE", spec, role="COMMANDER")


def test_build_agent_without_model_explains_which_env() -> None:
    with pytest.raises(MatchConfigError, match="CG_LLM_MODEL"):
        build_agent("BLUE", parse_agent_selector("llm"), role="COMMANDER")


def test_build_agent_custom_endpoint_needs_no_key() -> None:
    spec = AgentSpec(adapter="llm", model="m", base_url="http://127.0.0.1:8000/v1")
    agent = build_agent("RED", spec, role="COMMANDER")
    assert agent.describe().max_latency_ms == 4000


def test_build_agent_custom_endpoint_from_env_needs_no_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("CG_LOCAL_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.delenv("CG_LOCAL_API_KEY", raising=False)
    spec = AgentSpec(adapter="llm", model="local-model", base_url_env="CG_LOCAL_BASE_URL")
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
commander = { adapter = "llm", model = "model-a", base_url_env = "CG_BASE_URL", cadence_ticks = 90 }
battalion = { adapter = "llm", model = "model-b", base_url_env = "CG_BASE_URL" }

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
    assert config.sides["BLUE"].battalion.model == "model-b"
    assert config.sides["BLUE"].commander.cadence_ticks == 90
    assert config.budget.price().usd_milli_per_1k_in_cached == 75


def test_env_names_are_listed_without_values() -> None:
    """서버 `/config`가 알리는 것은 이름뿐이다 — 값이 새지 않는지 확인한다(N-13)."""
    os.environ.setdefault("CG_LLM_BASE_URL", "http://127.0.0.1:1/v1")
    from commandgrid.harness.runner import api_key_env_names, base_url_env_names, model_env_names

    assert base_url_env_names("BLUE")[0] == "CG_BLUE_LLM_BASE_URL"
    assert "CG_LLM_BASE_URL" in base_url_env_names("RED")
    assert api_key_env_names("BLUE")[0] == "CG_BLUE_LLM_API_KEY"
    assert "CG_LLM_MODEL" in model_env_names("RED")
