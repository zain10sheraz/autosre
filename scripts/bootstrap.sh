#!/usr/bin/env bash
# One-time setup: checks tools, creates .env, installs deps and git hooks.
set -euo pipefail

cd "$(dirname "$0")/.."

echo "== AutoSRE bootstrap =="

missing=0
for tool in git docker uv make; do
  if command -v "$tool" >/dev/null 2>&1; then
    echo "  ok       $tool"
  else
    echo "  MISSING  $tool"
    missing=1
  fi
done
for tool in gh node k3d kubectl helm; do
  if command -v "$tool" >/dev/null 2>&1; then
    echo "  ok       $tool"
  else
    echo "  later    $tool (needed from Day 12/13, install when you can)"
  fi
done

if [ "$missing" -eq 1 ]; then
  echo
  echo "Install the missing tools first:"
  echo "  uv:     curl -LsSf https://astral.sh/uv/install.sh | sh"
  echo "  docker: Docker Desktop with the WSL2 backend (Windows) or docker.io (Linux)"
  exit 1
fi

if docker info >/dev/null 2>&1; then
  mem_bytes=$(docker info --format '{{.MemTotal}}')
  echo "  Docker memory: $((mem_bytes / 1024 / 1024)) MB"
else
  echo "  Docker is installed but not running. Start Docker Desktop and re-run."
  exit 1
fi

if [ ! -f .env ]; then
  cp .env.example .env
  echo "  created .env from .env.example -> add GEMINI_API_KEY and GROQ_API_KEY"
else
  echo "  .env already exists"
fi

uv sync
if [ -d .git ]; then
  uv run pre-commit install
else
  echo "  (run 'git init -b main' then 'uv run pre-commit install' to enable hooks)"
fi

echo
echo "Next: fill in .env, then run: make up && make llm-ping && make test"
