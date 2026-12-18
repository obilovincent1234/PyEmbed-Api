"""Wrapper timeout + validation tests (no live resolver/network calls).

Run on GitHub Actions (see .github/workflows/test.yml). The timeout test is
a regression test for the old `with ThreadPoolExecutor` block, whose exit
waited for the hung worker and defeated future.result(timeout=...).
"""
from __future__ import annotations

import os
import time

os.environ.pop("PYEMBED_API_KEY", None)
os.environ.pop("SHOWBOX_UI_COOKIE", None)

import pytest  # noqa: E402
from fastapi import HTTPException  # noqa: E402

import server  # noqa: E402


@pytest.fixture()
def slow_provider(monkeypatch):
    monkeypatch.setitem(server._BY_KEY, "slowtest", ("tests._unused", "Unused"))
    monkeypatch.setenv("RESOLVE_TIMEOUT_SECONDS", "1")

    def slow(*args, **kwargs):
        time.sleep(3)
        return {"status": "success", "playable_urls": [{"url": "https://example.com/x.m3u8"}]}

    monkeypatch.setattr(server, "_run_one", slow)
    return "slowtest"


def test_timeout_returns_promptly(slow_provider):
    start = time.monotonic()
    out = server._resolve_inner(slow_provider, "550", "movie", None, None)
    elapsed = time.monotonic() - start
    assert elapsed < 2.5  # old code blocked ~3s (full worker runtime)
    assert out["ok"] is False
    assert out["success"] is False
    assert "timed out" in str(out["error"])
    assert out["response_time_ms"] < 2500
    assert out["checked_at"]
    assert out["provider"] == "slowtest"
    assert out["media_type"] == "movie"
    assert out["tmdb_id"] == "550"


def test_success_response_shape(monkeypatch):
    monkeypatch.setitem(server._BY_KEY, "fasttest", ("tests._unused", "Unused"))
    monkeypatch.setattr(
        server,
        "_run_one",
        lambda *a, **k: {"status": "success", "playable_urls": [{"url": "https://e/x.mp4", "quality": "1080p"}]},
    )
    out = server._resolve_inner("fasttest", "1399", "tv", 1, 3)
    assert out["ok"] is True and out["success"] is True
    assert out["error"] is None
    assert out["results"] == [{"url": "https://e/x.mp4", "quality": "1080p"}]
    assert out["season"] == 1 and out["episode"] == 3
    assert isinstance(out["response_time_ms"], int)


def test_validation_errors(slow_provider):
    with pytest.raises(HTTPException) as e:
        server._resolve_inner("does-not-exist", "550", "movie", None, None)
    assert e.value.status_code == 404

    with pytest.raises(HTTPException) as e:
        server._resolve_inner(slow_provider, "", "movie", None, None)
    assert e.value.status_code == 422

    with pytest.raises(HTTPException) as e:
        server._resolve_inner(slow_provider, "550", "book", None, None)
    assert e.value.status_code == 422

    with pytest.raises(HTTPException) as e:
        server._resolve_inner(slow_provider, "550", "tv", "abc", 1)
    assert e.value.status_code == 422
