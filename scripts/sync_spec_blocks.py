"""SPEC.md의 `# file:` 코드 블록을 src/commandgrid 실제 파일과 동기화한다(1회성 마이그레이션).

사용: uv run python scripts/sync_spec_blocks.py
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "SPEC.md"
SRC = ROOT / "src" / "commandgrid"
FENCE = re.compile(r"```python\n(# file: src/commandgrid/[a-z_/]+\.py\n.*?)```", re.DOTALL)
HEADER = re.compile(r"# file: (src/commandgrid/[a-z_/]+\.py)")


def main() -> int:
    text = SPEC.read_text()
    replaced: list[str] = []
    missing: list[str] = []

    def sub(match: re.Match[str]) -> str:
        body = match.group(1)
        rel = HEADER.match(body).group(1)  # type: ignore[union-attr]
        source = ROOT / rel
        if not source.exists():
            missing.append(rel)
            return match.group(0)
        replaced.append(rel)
        return f"```python\n# file: {rel}\n{source.read_text().rstrip()}\n```"

    new_text = FENCE.sub(sub, text)
    SPEC.write_text(new_text)
    print(f"synced {len(replaced)} blocks")
    for rel in replaced:
        print(" ", rel)
    if missing:
        print("MISSING:", missing)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
