from __future__ import annotations

import time

from fastapi import FastAPI, Request
from fastapi.responses import Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

REQUEST_COUNT = Counter(
    "amnezia_api_http_requests_total",
    "Total HTTP requests processed by the API",
    ("method", "path", "status"),
)
REQUEST_LATENCY = Histogram(
    "amnezia_api_http_request_duration_seconds",
    "HTTP request latency in seconds",
    ("method", "path"),
)


def register_metrics(app: FastAPI) -> None:
    @app.middleware("http")
    async def metrics_middleware(request: Request, call_next):
        started = time.perf_counter()
        response = await call_next(request)
        duration = time.perf_counter() - started
        path = request.url.path
        REQUEST_COUNT.labels(
            method=request.method,
            path=path,
            status=str(response.status_code),
        ).inc()
        REQUEST_LATENCY.labels(method=request.method, path=path).observe(duration)
        return response

    @app.get(
        "/metrics",
        include_in_schema=False,
        summary="Prometheus metrics",
    )
    async def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
