"""공통 픽스처: 봇 페어, 기준 시나리오, OpenAI 호환 스텁 서버."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from commandgrid.agents import RuleBotAdapter
from commandgrid.scenarios import build_beachhead_scenario


def bots() -> dict[str, RuleBotAdapter]:
    return {"BLUE": RuleBotAdapter("BLUE"), "RED": RuleBotAdapter("RED")}


@pytest.fixture
def world():
    return build_beachhead_scenario(seed=7)


def chat_completion(
    content: str,
    *,
    prompt_tokens: int = 1200,
    completion_tokens: int = 80,
    cached_tokens: int | None = 1024,
) -> dict[str, Any]:
    """OpenAI `chat.completion` 응답 본문. `cached_tokens=None`이면 캐시 정보를 빼서 보낸다."""
    usage: dict[str, Any] = {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
    }
    if cached_tokens is not None:
        usage["prompt_tokens_details"] = {"cached_tokens": cached_tokens}
    return {
        "id": "chatcmpl-stub",
        "object": "chat.completion",
        "created": 0,
        "model": "stub-model",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": usage,
    }


def first_unit_id(payload: dict[str, Any]) -> str | None:
    """관측 payload의 **열 지향** 유닛 표(§7.3 L1d)에서 첫 유닛 id. 비었으면 None.

    payload의 `own_units`는 `{"fields": [...], "rows": [[...]]}`다 — 필드 이름이 행마다 반복되지
    않는다(L1d). 표를 읽는 테스트는 이 함수를 쓴다.
    """
    table = payload.get("own_units")
    if not isinstance(table, dict):
        return None
    fields = table.get("fields") or []
    rows = table.get("rows") or []
    if not rows or "unit_id" not in fields:
        return None
    return str(rows[0][fields.index("unit_id")])


class StubOpenAI:
    """OpenAI 호환 `chat/completions` 스텁 — 루프백 HTTP로 실제 `AsyncOpenAI` 왕복을 만든다.

    외부 네트워크는 쓰지 않는다(N-14). 큐에 넣은 응답을 순서대로 돌려주고, 큐가 비면
    `default`(없으면 빈 명령)로 답한다.
    """

    def __init__(self) -> None:
        self.requests: list[dict[str, Any]] = []
        self._replies: list[tuple[dict[str, Any], float]] = []
        self._lock = threading.Lock()
        self.default: tuple[dict[str, Any], float] | None = None
        #: 큐가 비었을 때 요청을 보고 응답을 만드는 콜백(매치 통합 테스트용).
        self.handler: Callable[[dict[str, Any]], dict[str, Any]] | None = None
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self))
        self._server.daemon_threads = True
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}/v1"

    def start(self) -> StubOpenAI:
        self._thread.start()
        return self

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def queue(self, body: dict[str, Any], *, delay_s: float = 0.0) -> None:
        with self._lock:
            self._replies.append((body, delay_s))

    def set_default(self, body: dict[str, Any]) -> None:
        self.default = (body, 0.0)

    def _next(self, request: dict[str, Any]) -> tuple[dict[str, Any], float]:
        with self._lock:
            if self._replies:
                return self._replies.pop(0)
        if self.default is not None:
            return self.default
        if self.handler is not None:
            return self.handler(request), 0.0
        return chat_completion('{"orders": []}'), 0.0


def _handler_for(stub: StubOpenAI) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_POST(self) -> None:
            length = int(self.headers.get("content-length", "0") or 0)
            raw = self.rfile.read(length) if length else b"{}"
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                payload = {"raw": raw.decode("utf-8", "replace")}
            with stub._lock:
                stub.requests.append(payload)
            body, delay_s = stub._next(payload)
            if delay_s:
                time.sleep(delay_s)
            data = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            return None

    return Handler


@pytest.fixture
def openai_stub() -> Iterator[StubOpenAI]:
    stub = StubOpenAI().start()
    try:
        yield stub
    finally:
        stub.close()
