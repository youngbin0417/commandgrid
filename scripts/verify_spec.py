"""SPEC.md 코드 블록을 추출해 문법·import·스모크 체크를 다시 돌린다.

사용:
    cd projects/commandgrid
    uv run python scripts/verify_spec.py

검사:
1. SPEC.md의 모든 ```python 블록이 `# file: src/commandgrid/...` 헤더를 갖는가
   (헤더 없는 블록은 계약 코드가 아닌 예시/설정으로 AST 파싱만 한다)
2. AST 파싱이 되는가 (문법 오류 0)
3. 추출한 모듈이 `src/commandgrid`의 실행 코드와 같은가 (문서-코드 드리프트)
4. 추출한 패키지만으로 스모크 테스트가 통과하는가

Phase 0에서는 design/contract 사본과 비교했지만, Phase 1-A에서 계약 코드가
`src/commandgrid`로 승격됨에 따라 이제 src와 비교한다.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "SPEC.md"
SRC = ROOT / "src" / "commandgrid"
SMOKE = ROOT / "design" / "contract" / "smoke_test.py"
BUILD = ROOT / ".verify"
FENCE = re.compile(r"```python\n(.*?)```", re.DOTALL)
HEADER = re.compile(r"# file: (src/commandgrid/[a-z_/]+\.py)")

INITS = {
    "commandgrid/__init__.py": '"CommandGrid — SPEC.md에서 추출한 계약 패키지."',
    "commandgrid/core/__init__.py": '"순수 엔진 코어."',
    "commandgrid/agents/__init__.py": '"어댑터 구현."',
    "commandgrid/scenarios/__init__.py": '"시나리오 팩토리."',
}


def fail(message: str) -> None:
    print(f"FAIL {message}")
    raise SystemExit(1)


def main() -> int:
    text = SPEC.read_text()
    blocks = FENCE.findall(text)
    if not blocks:
        fail("no python code blocks found in SPEC.md")

    if BUILD.exists():
        shutil.rmtree(BUILD)
    (BUILD / "commandgrid").mkdir(parents=True)
    for rel, _docstring in INITS.items():
        target = BUILD / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f'"""{_docstring.removeprefix(chr(34)).removesuffix(chr(34))}"""\n')

    extracted: dict[str, str] = {}
    headerless = 0
    for index, block in enumerate(blocks, start=1):
        lines = block.splitlines()
        if not lines:
            continue
        match = HEADER.search("\n".join(lines[:2]))
        if match is None:
            # 코드 블록이 python이지만 파일 헤더가 없으면 계약 코드가 아니다 (예시/설정)
            try:
                ast.parse(block)
            except SyntaxError as exc:
                fail(f"block #{index} syntax error: {exc}")
            headerless += 1
            continue
        rel = match.group(1)
        body = "\n".join(lines[1:]).rstrip("\n") + "\n"
        try:
            ast.parse(body)
        except SyntaxError as exc:
            fail(f"{rel} syntax error: {exc}")
        target = BUILD / Path(rel).relative_to("src/commandgrid")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
        extracted[rel] = body

    documented = sorted(rel.removeprefix("src/") for rel in extracted)
    actual = sorted(
        f"commandgrid/{p.relative_to(SRC).as_posix()}"
        for p in SRC.rglob("*.py")
        if p.name != "__init__.py"
    )
    if documented != actual:
        fail(f"module set mismatch\n  doc: {documented}\n  src: {actual}")

    for rel, body in extracted.items():
        source = SRC / Path(rel).relative_to("src/commandgrid")
        if source.read_text().rstrip("\n") + "\n" != body:
            fail(f"{rel} differs from src/commandgrid copy")

    print(
        f"OK   {len(extracted)} modules parsed, {len(blocks)} blocks checked"
        f" ({headerless} headerless examples)"
    )
    print("OK   doc code == src/commandgrid code")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(BUILD)
    proc = subprocess.run(
        [sys.executable, str(SMOKE)],
        cwd=str(ROOT),
        check=False,
        env=env,
        capture_output=True,
        text=True,
    )
    tail = proc.stdout.strip().splitlines()[-2:]
    if proc.returncode != 0:
        print(proc.stdout[-3000:])
        print(proc.stderr[-3000:])
        fail("smoke test against doc-extracted package failed")
    for line in tail:
        print(f"OK   {line}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
