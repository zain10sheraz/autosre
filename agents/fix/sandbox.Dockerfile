# Throwaway test runner for proposed fixes: ShopLite's dependencies + pytest, nothing else.
# Built on demand by agents.fix.sandbox from the victim-app directory:
#   docker build -t autosre-sandbox -f agents/fix/sandbox.Dockerfile victim-app
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
COPY requirements.txt /tmp/requirements.txt
RUN uv pip install --system --no-cache -r /tmp/requirements.txt pytest fakeredis
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
USER 10001
