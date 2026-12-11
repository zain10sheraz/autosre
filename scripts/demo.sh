#!/usr/bin/env bash
# The whole AutoSRE demo from the browser: ShopLite + observability, the control-plane API with
# demo fault controls, and the console. Ctrl-C stops the API and the console (containers stay up;
# `make down` stops them). Needs AUTOSRE_API_TOKEN in .env (any long random string) and node.
set -euo pipefail
cd "$(dirname "$0")/.."

set -a; [ -f .env ] && . ./.env; set +a
if [ -z "${AUTOSRE_API_TOKEN:-}" ]; then
  echo "Set AUTOSRE_API_TOKEN in .env first (e.g. openssl rand -hex 16); the console asks for it."
  exit 1
fi

export PATH="$HOME/.local/share/fnm:$PATH"
command -v fnm >/dev/null && eval "$(fnm env)"
command -v node >/dev/null || { echo "node is missing: see docs/learning/day13.md"; exit 1; }

echo "== starting ShopLite, Postgres, Redis, Prometheus, Loki (this uses most of the RAM)"
docker compose --profile core --profile app --profile obs up -d --build \
  postgres redis orders payments inventory prometheus loki alloy
[ -d console/node_modules ] || (cd console && npm install --no-audit --no-fund)

echo "== API on :8000 (demo controls on), console on :3001"
AUTOSRE_DEMO=1 AUTOSRE_CORS_ORIGINS="http://localhost:3001,http://localhost:3000" \
  uv run uvicorn api.main:make_app --factory --host 127.0.0.1 --port 8000 &
API=$!
trap 'kill $API 2>/dev/null || true' EXIT
echo
echo "  Console:  http://localhost:3001   (paste the API token into the box top right)"
echo "  Flow:     Inject fault -> wait ~90 s -> Investigate -> watch the live trace -> Approve"
echo
cd console && npm run dev
