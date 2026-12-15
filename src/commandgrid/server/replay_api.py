"""리플레이·아티팩트 조회 (SPEC §7.3, §7.4). 파일을 새로 쓰지 않고 읽기만 한다."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..harness.artifacts import ARTIFACT_NAMES, ArtifactStore
from ..harness.replay import ReplayVerification, verify_replay


class ArtifactsUnavailable(RuntimeError):
    """`record = false`로 만든 매치에는 아티팩트가 없다."""


def _store(store: ArtifactStore | None) -> ArtifactStore:
    if store is None:
        raise ArtifactsUnavailable("match was created with record = false")
    return store


def artifacts_listing(store: ArtifactStore | None) -> dict[str, Any]:
    target = _store(store)
    return {
        "match_id": target.match_id,
        "root": str(target.root),
        "artifacts": list(target.listing()),
    }


def replay_summary(store: ArtifactStore | None, *, verify: bool = False) -> dict[str, Any]:
    target = _store(store)
    summary: dict[str, Any] = {
        "match_id": target.match_id,
        "manifest": target.read_json("manifest.json"),
        "artifact_names": list(ARTIFACT_NAMES),
        "available": [row["name"] for row in target.listing()],
        "hashes": target.read_hashes() if target.exists("replay/hashes.json") else {},
        "counts": {
            "orders": len(target.read_orders()),
            "events": len(target.read_events()),
            "lock_updates": len(target.read_locks()),
        },
    }
    if verify:
        verification: ReplayVerification = verify_replay(target)
        summary["verification"] = verification.as_dict()
    return summary


def artifact_file(store: ArtifactStore | None, name: str) -> Path:
    """화이트리스트 안의 파일만 돌려준다. 없으면 KeyError."""
    target = _store(store)
    path = target.path(name)
    if not path.is_file():
        raise FileNotFoundError(name)
    return path
