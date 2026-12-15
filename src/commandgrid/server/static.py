"""빌드된 웹 UI(`web/dist`) 정적 서빙 (SPEC §7.1, §9).

웹은 TypeScript + Canvas 2D로 작성하고 Vite로 빌드해 `web/dist`에 둔다. 서버는 그 산출물을
그대로 서빙할 뿐, 화면 로직을 갖지 않는다. 빌드가 없으면 서버는 API만 제공하고 `/`에는
빌드 방법을 적은 안내 페이지를 돌려준다(헤드리스 실행을 막지 않는다).

경로 우선순위: 인자 `dist` → 환경변수 `CG_WEB_DIST` → 저장소의 `web/dist`.
"""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

#: 빌드 산출물 위치를 바꾸는 환경변수(배포·테스트용).
WEB_DIST_ENV: str = "CG_WEB_DIST"

_MISSING_PAGE = """<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><title>CommandGrid</title>
<style>body{{font-family:system-ui,sans-serif;margin:3rem;line-height:1.6;color:#e6edf3;
background:#0d1117}}code{{background:#161b22;padding:.15rem .35rem;border-radius:4px}}
a{{color:#58a6ff}}</style></head>
<body><h1>CommandGrid</h1>
<p>웹 UI가 아직 빌드되지 않았습니다. API는 정상 동작합니다.</p>
<pre><code>cd web
npm ci
npm run build      # → web/dist
</code></pre>
<p>빌드 후 이 페이지를 새로 고치면 지도가 뜹니다. 빌드 없이 API만 쓰려면
<code>/healthz</code>·<code>/matches</code>를 사용하세요.</p>
</body></html>
"""


def default_web_dist() -> Path:
    """저장소 기준 `web/dist`. 설치된 패키지에서는 `CG_WEB_DIST`로 지정한다."""
    source_root = Path(__file__).resolve().parents[3]
    return source_root / "web" / "dist"


def web_dist_path(dist: Path | str | None = None) -> Path | None:
    """빌드된 UI 디렉터리. `index.html`이 없으면 `None`(빌드 없음)."""
    if dist is not None:
        candidate = Path(dist)
    elif os.environ.get(WEB_DIST_ENV):
        candidate = Path(os.environ[WEB_DIST_ENV])
    else:
        candidate = default_web_dist()
    return candidate if (candidate / "index.html").is_file() else None


def mount_web(app: FastAPI, *, dist: Path | str | None = None) -> bool:
    """`app`에 웹 UI를 붙인다. 빌드가 있으면 True, 없으면 안내 페이지만 두고 False."""
    resolved = web_dist_path(dist)
    if resolved is None:

        @app.get("/", response_class=HTMLResponse, include_in_schema=False)
        def missing_web_ui() -> HTMLResponse:
            return HTMLResponse(_MISSING_PAGE)

        return False

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def index() -> HTMLResponse:
        return HTMLResponse((resolved / "index.html").read_text(encoding="utf-8"))

    app.mount("/", StaticFiles(directory=resolved, html=True), name="web")
    return True
