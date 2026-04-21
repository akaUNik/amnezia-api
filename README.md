# Amnezia API

![Python](https://img.shields.io/badge/python-%3E%3D3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/fastapi-0.x-009688?logo=fastapi&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green.svg)

FastAPI service for remote Amnezia VPN management. It exposes a compact authenticated API for client provisioning, server status, backup import/export, and protocol-specific operations for AmneziaWG, AmneziaWG 2.0, and Xray.

## Supported Protocols

- `amneziawg`
- `amneziawg2`
- `xray`

## Quick Start

### Local development

```bash
bash ./scripts/setup.sh
```

`./scripts/setup.sh` prepares `.env`, generates a fresh `FASTIFY_API_KEY`, auto-detects `SERVER_PUBLIC_HOST` and `DOCKER_GID` when possible, then starts the app with reload enabled.

The service reads `FASTIFY_ROUTES` for host and port compatibility with the previous deployment model.

### Docker

```bash
bash ./scripts/setup.sh --env-only
docker compose up --build
```

Review `.env` after the setup step and make sure `SERVER_PUBLIC_HOST` matches the public address your VPN clients should use.

The container expects access to the Docker socket so it can inspect and manage the protocol containers.

## API

- Swagger UI: `http://<server>/docs`
- OpenAPI JSON: `http://<server>/openapi.json`
- Metrics: `http://<server>/metrics`
- Healthcheck: `http://<server>/healthz`

All application routes except `/healthz` and `/metrics` require:

```http
x-api-key: <FASTIFY_API_KEY>
```

## Configuration

The primary runtime settings live in `.env`:

- `FASTIFY_ROUTES`
- `FASTIFY_API_KEY`
- `PROTOCOLS_ENABLED`
- `SERVER_ID`
- `SERVER_NAME`
- `SERVER_REGION`
- `SERVER_WEIGHT`
- `SERVER_MAX_PEERS`
- `SERVER_PUBLIC_HOST`
- `ENV`

If `PROTOCOLS_ENABLED` is empty, the service auto-detects supported protocols from running Docker containers.

## Testing

```bash
uv run pytest
```

## Project Layout

```text
app/
  api/
  core/
  integrations/
  models/
  services/
tests/
```

## License

MIT. See `LICENSE`.
