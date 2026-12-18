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
import time
from datetime import datetime, timezone
from hmac import compare_digest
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
    if expected and not compare_digest((x_api_key or "").encode(), expected.encode()):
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


def _coerce_episode_part(value, name: str, minimum: int):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise HTTPException(status_code=422, detail=f"{name} must be an integer")
    try:
        ivalue = int(value)
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{name} must be an integer")
    if ivalue < minimum:
        raise HTTPException(status_code=422, detail=f"{name} must be >= {minimum}")
    return ivalue


def _resolve_inner(provider: str, tmdb_id: str, media_type: str, season, episode) -> dict:
    provider = str(provider or "").strip().lower()
    if provider not in _BY_KEY:
        raise HTTPException(status_code=404, detail=f"unknown provider {provider!r}")
    tmdb_id = str(tmdb_id or "").strip()
    if not tmdb_id.isdigit():
        raise HTTPException(status_code=422, detail="tmdb_id is required and must be numeric")
    media_type = str(media_type or "movie").strip().lower()
    if media_type not in ("movie", "tv"):
        raise HTTPException(status_code=422, detail="type must be 'movie' or 'tv'")
    season = _coerce_episode_part(season, "season", 0)
    episode = _coerce_episode_part(episode, "episode", 1)
    try:
        timeout_seconds = max(5, min(300, int(os.environ.get("RESOLVE_TIMEOUT_SECONDS") or "90")))
    except ValueError:
        timeout_seconds = 90
    started = time.monotonic()
    # NOTE: do NOT use `with ThreadPoolExecutor(...)` here — exiting the
    # context manager blocks until the worker finishes (shutdown(wait=True)),
    # so a hung resolver would blow straight past the timeout. Shut down
    # without waiting and cancel anything not yet started.
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(_run_one, provider, tmdb_id, media_type, season, episode)
    try:
        result = future.result(timeout=timeout_seconds)
    except FutureTimeout:
        result = {"status": "error", "message": f"resolver timed out after {timeout_seconds}s"}
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    elapsed_ms = int((time.monotonic() - started) * 1000)
    ok = isinstance(result, dict) and result.get("status") == "success"
    results = []
    if ok and isinstance(result, dict):
        results = result.get("playable_urls") or result.get("streams") or []
    return {
        # Legacy keys (existing nexthour-automation adapter reads ok/result).
        "ok": ok,
        "provider": provider,
        "result": result,
        # Standardised contract fields.
        "success": ok,
        "media_type": media_type,
        "tmdb_id": tmdb_id,
        "season": season,
        "episode": episode,
        "results": results,
        "error": None if ok else ((result or {}).get("message") if isinstance(result, dict) else "resolver failed"),
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "response_time_ms": elapsed_ms,
    }
