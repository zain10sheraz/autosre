# Deploying AutoSRE

AutoSRE is two containers (API + console) and a Postgres database. This guide takes a fresh Linux
server (any 1 GB+ VPS) to a public, HTTPS, password-protected console.

## 1. What runs where

| Piece | Image | Port | Notes |
| --- | --- | --- | --- |
| `api` | `api/Dockerfile` | 8000 | FastAPI control plane; sign-in, incidents, approvals, benchmark |
| `console` | `console/Dockerfile` | 3001 | Next.js UI. `NEXT_PUBLIC_API_URL` is baked in **at build time** |
| `postgres` | `pgvector/pgvector` | 5432 | incident store + memory (internal only) |

Without Prometheus, Loki and ShopLite reachable from the API, the console shows stored incidents (the
demo set below) and the benchmark, but a *new* live investigation has nothing to look at.

## 2. Configure

```bash
cp .env.example .env
```

Set at least:

| Variable | Value |
| --- | --- |
| `AUTOSRE_ADMIN_EMAIL` | the sign-in email |
| `AUTOSRE_ADMIN_PASSWORD` | a **long random** password (`openssl rand -base64 24`) |
| `AUTOSRE_SESSION_SECRET` | `openssl rand -hex 32` (sessions survive restarts only if this is fixed) |
| `AUTOSRE_API_TOKEN` | `openssl rand -hex 16` (for scripts and `curl`) |
| `AUTOSRE_CORS_ORIGINS` | the console's public URL, e.g. `https://autosre.example.com` |
| `NEXT_PUBLIC_API_URL` | the API's public URL, e.g. `https://api.autosre.example.com` |
| `GEMINI_API_KEY` / `GROQ_API_KEY` | LLM keys (only needed for new investigations) |
| `POSTGRES_PASSWORD` | change it from the default |

`NEXT_PUBLIC_API_URL` is read when the console image is **built**, so rebuild after changing it.

Optional, for many visitors (all have safe defaults):

| Variable | Default | Meaning |
| --- | --- | --- |
| `AUTOSRE_GUESTS` | off | `1` adds an "Explore as a guest" button: read-only sessions (2 h) that can browse everything and change nothing, so you can share the link publicly without giving out the admin password |
| `AUTOSRE_TRUST_PROXY` | off | **`1` when the API sits behind Caddy/nginx**, so rate limits count each visitor's real IP (`X-Forwarded-For`) instead of the proxy's. Never set it if port 8000 is reachable directly: the header would be forgeable |
| `AUTOSRE_RATE_PER_MINUTE` | 300 | requests per visitor IP per minute |
| `AUTOSRE_WRITE_PER_MINUTE` | 30 | POST requests per IP per minute |
| `AUTOSRE_LOGIN_PER_MINUTE` | 8 | sign-in attempts per IP per minute |
| `AUTOSRE_MAX_QUEUE` | 5 | investigations allowed to wait behind the running one |
| `AUTOSRE_MAX_STREAMS` | 40 | simultaneous live-trace viewers |

## 3. Start

```bash
make up-web          # docker compose --profile core --profile web up -d --build
docker compose exec api python -m api.seed_demo   # loads 5 real recorded incidents (locally: make seed-demo)
```

Check: `curl http://localhost:8000/health` returns `{"status":"ok", ... "store":"PgIncidentStore"}`.
If it says `InMemoryIncidentStore`, the API could not reach Postgres.

## 4. HTTPS with Caddy (automatic certificates)

Point two DNS records (`autosre.example.com`, `api.autosre.example.com`) at the server, then:

```caddyfile
autosre.example.com {
    reverse_proxy localhost:3001
}
api.autosre.example.com {
    reverse_proxy localhost:8000
}
```

Run Caddy on the host (`apt install caddy`, put this in `/etc/caddy/Caddyfile`, `systemctl reload caddy`).
Then publish only ports 80/443: do not expose 5432 or 8000/3001 in the firewall.

The live-trace stream is Server-Sent Events; Caddy streams it without extra config. With nginx add
`proxy_buffering off;` for the API location.

## 5. Security checklist

- Sign-in is **one admin account** with a signed 12-hour session, plus optional read-only guests. Good for a demo or a small team; it is
  not a user database. Rotate `AUTOSRE_SESSION_SECRET` to sign everyone out.
- Wrong passwords are delayed 0.5 s and sign-in is limited to 8 attempts per minute per IP, but there is no account lockout: use a long random password.
- The session token lives in the browser's `localStorage`; serve only over HTTPS.
- Approving an incident runs one audited action (publish a PR, restart an allow-listed service). It never
  merges, and the guardrails in `configs/agents.yaml` still apply.
- Never commit `.env`. LLM keys stay on the server.

## 6. Many users at once

What the API does so that a crowd of visitors cannot take it down (all in `api/limits.py`, tested in
`tests/test_api_scale.py`):

- **Rate limits** per IP (general, writes, sign-in), answered with `429` and a `Retry-After` header; the
  console shows the message. `/health` and `/metrics` are never throttled.
- **One investigation at a time, a short queue behind it.** The LLM free tier and a small machine cannot run
  several at once. Extra requests wait as `queued` (up to `AUTOSRE_MAX_QUEUE`), then get a clear `429`.
- **Live traces cost no thread.** Streams are async and capped; past the cap the console falls back to
  polling, so a page never freezes.
- **Database connection pool** (up to 10 connections shared by everyone) and a 2-second read cache, so a burst of
  readers shares one query.
- **Load shedding:** beyond 500 open connections uvicorn answers `503` instead of exhausting memory.
- **Run one API process** (no `--workers`): the queue, stream cap and limits are per process. Scale by giving the
  container more CPU and memory, not by adding workers.

Check it yourself: `AUTOSRE_GUESTS=1`, then `make loadtest USERS=100 STREAMS=40 DURATION=20`. All requests come
from one IP, so for raw capacity numbers raise `AUTOSRE_RATE_PER_MINUTE` and `AUTOSRE_WRITE_PER_MINUTE` first.

## 7. Update / stop

```bash
git pull && make up-web          # rebuilds changed images
docker compose --profile core --profile web down
```
