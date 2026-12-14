# Fork notes (obilovincent1234/PyEmbed-Api)

This is a fork of `Inside4ndroid/PyEmbed-Api` (upstream, Nov 2026) kept
under the personal account so the project survives independently.

## Upstream licence status — read before redistributing
The upstream repository ships **no LICENSE file**, which means all rights
are reserved by default: you may fork/run it for personal use under
GitHub's terms, but copying these resolvers into a commercial product
needs the author's permission. Ask the author (GitHub issue on the
upstream repo) before any redistribution or commercial reuse.

## Fixes applied in this fork
- Removed hardcoded TMDB API keys from all resolvers (14 files); the key
  now comes from the `TMDB_API_KEY` environment variable. **Set your own
  TMDB key wherever this runs.**
- Added `server.py` — a small FastAPI wrapper exposing the resolvers over
  HTTP (`GET /health`, `GET /providers`, `GET|POST /resolve`), mirroring
  the aggregate script's calling convention, with per-resolver timeouts
  and an optional `PYEMBED_API_KEY` (`X-API-Key` header).
- Added `render.yaml` (Render blueprint: uvicorn server) and FastAPI/
  uvicorn to `requirements.txt`.
- `movieblast.py` still contains an upstream provider token literal —
  left as-is because the resolver breaks without it; treat as upstream
  shared material, not a personal secret.

## Deploy (Render)
New Web Service → connect this fork → build `pip install -r requirements.txt`,
start `uvicorn server:app --host 0.0.0.0 --port $PORT` → env: `TMDB_API_KEY`
(required), `PYEMBED_API_KEY` (recommended), `SHOWBOX_UI_COOKIE` (only for
the showbox resolver). The NextHour Python backend calls it via
`PYEMBED_API_BASE`.
