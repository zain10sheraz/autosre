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

- Sign-in is **one admin account** with a signed 12-hour session. Good for a demo or a small team; it is
  not a user database. Rotate `AUTOSRE_SESSION_SECRET` to sign everyone out.
- Wrong passwords are delayed 0.5 s, but there is no lockout: use a long random password.
- The session token lives in the browser's `localStorage`; serve only over HTTPS.
- Approving an incident runs one audited action (publish a PR, restart an allow-listed service). It never
  merges, and the guardrails in `configs/agents.yaml` still apply.
- Never commit `.env`. LLM keys stay on the server.

## 6. Update / stop

```bash
git pull && make up-web          # rebuilds changed images
docker compose --profile core --profile web down
```
