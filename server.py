"""HTTP wrapper around the PyEmbed resolvers (fork addition).

Exposes the standalone resolver scripts as a small JSON API so the
NextHour Python automation backend can call them like the TMDB-Embed
Node service:

  GET  /health
  GET  /providers
  GET  /resolve?provider=castle&tmdb_id=550&type=movie&season=&episode=
  POST /resolve {"provider": "...", "tmdb_id": ..., "type": "movie"|"tv",
                 "season": ..., "episode": ...}

Optional shared key: set PYEMBED_API_KEY to require `X-API-Key` on /resolve.
TMDB lookups use the TMDB_API_KEY env var (no hardcoded keys in this fork).
ShowBox additionally needs SHOWBOX_UI_COOKIE in the environment.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "providers"))

app = FastAPI(title="PyEmbed wrapper", version="1.0.0")

RESOLVERS: list[tuple[str, str, str]] = []
try:
    import get_all_tmdb as _agg

    RESOLVERS = list(_agg.RESOLVERS)
except Exception:
    RESOLVERS = []
_BY_KEY = {key: (mod, cls) for mod, cls, key in RESOLVERS}


def require_key(x_api_key: str | None = Header(default=None)):
    expected = (os.environ.get("PYEMBED_API_KEY") or "").strip()
    if expected and (x_api_key or "") != expected:
        raise HTTPException(status_code=401, detail="Invalid API key")


@app.get("/health")
def health() -> dict:
    return {
        "ok": True,
        "service": "pyembed",
        "providers": len(RESOLVERS),
        "commit": (os.environ.get("RENDER_GIT_COMMIT") or "unknown")[:7],
    }


@app.get("/providers")
def providers() -> dict:
    return {"ok": True, "data": [key for _, _, key in RESOLVERS]}


def _run_one(provider: str, tmdb_id, media_type: str, season, episode) -> dict:
    entry = _BY_KEY.get(provider)
    if not entry:
        return {"status": "error", "message": f"unknown provider {provider!r}"}
    module_path, class_name = entry
    try:
        # Import/instantiate inside the guard: some resolvers fetch network
        # data at import time (e.g. streamflix) and must not 500 the wrapper.
        module = importlib.import_module(module_path)
        cls = getattr(module, class_name)
        kwargs = {}
        if provider == "showbox":
            cookie = (os.environ.get("SHOWBOX_UI_COOKIE") or "").strip()
            if not cookie:
                return {"status": "skipped", "message": "SHOWBOX_UI_COOKIE not configured"}
            kwargs["ui_cookie"] = cookie
        resolver = cls(**kwargs)
        if provider == "moviesdrive":
            result_json = resolver.resolve(
                tmdb_id=str(tmdb_id), media_type=media_type, season=season, episode=episode
            )
        else:
            result_json = resolver.resolve(
                url_or_id=str(tmdb_id), media_type=media_type, season=season, episode=episode
            )
    except Exception as e:
        return {"status": "error", "message": f"{type(e).__name__}: {e}"[:300]}
    try:
        return json.loads(result_json)
    except Exception:
        return {"status": "error", "message": "resolver returned non-JSON output"}


@app.get("/resolve", dependencies=[Depends(require_key)])
def resolve_get(provider: str, tmdb_id: str, type: str = "movie", season: int | None = None, episode: int | None = None) -> dict:
    return _resolve_inner(provider, tmdb_id, type, season, episode)


@app.post("/resolve", dependencies=[Depends(require_key)])
def resolve_post(payload: dict) -> dict:
    return _resolve_inner(
        str(payload.get("provider") or ""),
        str(payload.get("tmdb_id") or ""),
        str(payload.get("type") or "movie"),
        payload.get("season"),
        payload.get("episode"),
    )


def _resolve_inner(provider: str, tmdb_id: str, media_type: str, season, episode) -> dict:
    if provider not in _BY_KEY:
        raise HTTPException(status_code=404, detail=f"unknown provider {provider!r}")
    if not tmdb_id:
        raise HTTPException(status_code=422, detail="tmdb_id is required")
    with ThreadPoolExecutor(max_workers=1) as ex:
        future = ex.submit(_run_one, provider, tmdb_id, media_type, season, episode)
        try:
            result = future.result(timeout=90)
        except FutureTimeout:
            return {"ok": False, "provider": provider, "result": {"status": "error", "message": "resolver timed out after 90s"}}
    ok = isinstance(result, dict) and result.get("status") == "success"
    return {"ok": ok, "provider": provider, "result": result}
