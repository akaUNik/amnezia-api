FROM docker:cli AS dockercli

FROM python:3.12-slim AS runtime
WORKDIR /app

ENV PYTHONUNBUFFERED=1
ENV ENV=production
ENV PATH="/app/.venv/bin:${PATH}"

COPY --from=dockercli /usr/local/bin/docker /usr/local/bin/docker

RUN apt-get update \
  && apt-get install -y --no-install-recommends curl ca-certificates \
  && rm -rf /var/lib/apt/lists/* \
  && pip install --no-cache-dir uv \
  && useradd -r -u 10001 -g root appuser

COPY pyproject.toml README.md ./
RUN uv sync --no-dev

COPY app ./app

USER 10001

EXPOSE 4001

HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=6 \
  CMD python -c "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:4001/healthz').status == 200 else 1)"

CMD ["python", "-m", "app.main"]
