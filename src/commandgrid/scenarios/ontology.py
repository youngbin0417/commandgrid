"""온톨로지 카탈로그 로더 — `core/` 밖에서 **딱 한 번** 파일을 읽는다 (N-4/N-5).

데이터는 패키지에 포함된 `commandgrid/data/ontology.json`이다. 로더가 `scenarios/`에 있는 이유:

- `core/`는 파일 I/O를 하지 않는다. 엔진은 불변 `OntologyCatalog`만 받는다.
- 시나리오는 데이터 계층이다. 팩토리가 카탈로그를 골라 `WorldState`에 넣는다.
- 로드는 `importlib.resources`로 정적 1회(`lru_cache`)다. 매치 중에 파일을 다시 읽지 않으므로
  결정론·리플레이 계약이 흔들리지 않는다.

두 번째 시나리오도 **같은 카탈로그**를 쓴다. 카탈로그를 공유한다는 것이 엔진이 단일 시나리오에
묶이지 않았다는 증거다(§2.7).
"""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
from typing import Final

from ..core.ontology import OntologyCatalog

#: 패키지 안 카탈로그 파일. `commandgrid/data/`는 wheel에도 포함된다.
CATALOG_PACKAGE: Final[str] = "commandgrid"
CATALOG_DIR: Final[str] = "data"
CATALOG_FILE: Final[str] = "ontology.json"


def load_catalog_text(text: str) -> OntologyCatalog:
    """JSON 문서 → 카탈로그. 검증·정렬은 `OntologyCatalog`가 한다(순수)."""
    return OntologyCatalog.model_validate_json(text)


@lru_cache(maxsize=4)
def load_catalog() -> OntologyCatalog:
    """패키지에 포함된 기본 카탈로그를 읽는다. 한 번 읽고 캐시한다."""
    resource = files(CATALOG_PACKAGE).joinpath(CATALOG_DIR, CATALOG_FILE)
    return load_catalog_text(resource.read_text(encoding="utf-8"))


#: 기준 카탈로그. 모든 시나리오가 공유한다.
DEFAULT_CATALOG: Final[OntologyCatalog] = load_catalog()
