"""어댑터 구현. core는 이 패키지를 import하지 않는다."""

from .llm import OpenAICompatibleAdapter
from .rulebot import RuleBotAdapter

__all__ = ["OpenAICompatibleAdapter", "RuleBotAdapter"]
