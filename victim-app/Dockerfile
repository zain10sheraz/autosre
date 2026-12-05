# One image recipe for all three services: docker build --build-arg SERVICE=orders victim-app
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
ARG SERVICE
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
COPY requirements.txt .
RUN uv pip install --system --no-cache -r requirements.txt
COPY common/shoplite_common ./shoplite_common
COPY ${SERVICE}/app ./app
USER 10001
EXPOSE 8000
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
