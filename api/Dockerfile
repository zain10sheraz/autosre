# Control-plane API. Build from the repo root: docker build -f api/Dockerfile -t autosre-api .
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300
WORKDIR /app
# Dependencies first (cached layer).
COPY pyproject.toml uv.lock README.md ./
# The API never trains or serves models (ml/serve is a separate service), so no torch/sklearn/mlflow:
# only what `agents` imports from ml/. Versions match uv.lock.
RUN uv sync --frozen --no-cache --no-default-groups --no-install-project --extra services --group agents \
 && uv pip install --no-cache numpy==2.5.5 pandas==3.1.2 networkx==3.7 drain3==0.9.11
COPY gateway ./gateway
COPY agents ./agents
COPY api ./api
COPY ml ./ml
COPY chaos ./chaos
COPY configs ./configs
# only the published benchmark report (the console's Benchmark and Overview pages read it)
COPY bench/results ./bench/results
ENV PATH="/app/.venv/bin:$PATH" PYTHONPATH=/app
RUN useradd -u 10001 -m autosre
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "api.main:make_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--limit-concurrency", "500", "--timeout-keep-alive", "30"]
