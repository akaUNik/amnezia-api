#!/usr/bin/env bash
set -euo pipefail

MODE="run"
if [ "${1:-}" = "--env-only" ]; then
  MODE="env-only"
fi

ROOT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT_DIR"

readonly ENV_FILE="$ROOT_DIR/.env"

upsert_env_var() {
  local key="$1"
  local value="$2"

  [ ! -f "$ENV_FILE" ] && touch "$ENV_FILE"

  awk -v k="$key" -v v="$value" '
    BEGIN { found = 0 }
    /^[ \t]*#/ { print; next }
    {
      if ($0 ~ "^[ \\t]*" k "[ \\t]*=") {
        if (!found) { print k "=" v; found = 1; next }
      }
      print
    }
    END { if (!found) print k "=" v }
  ' "$ENV_FILE" > "$ENV_FILE.tmp" && mv "$ENV_FILE.tmp" "$ENV_FILE"
}

get_env_var() {
  local key="$1"

  [ ! -f "$ENV_FILE" ] && return 0

  local line
  line="$(grep -E "^[[:space:]]*$key[[:space:]]*=" "$ENV_FILE" | grep -Ev "^[[:space:]]*#" | head -n1 || true)"
  [ -z "$line" ] && return 0

  printf "%s" "$line" | sed -E "s/^[[:space:]]*$key[[:space:]]*=\\s*//" | sed -E 's/^"(.*)"$/\1/'
}

generate_api_key() {
  openssl rand -hex 32 2>/dev/null || \
  (head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n') || \
  (date +%s | shasum -a 256 | awk '{print $1}')
}

detect_public_host() {
  if command -v curl >/dev/null 2>&1; then
    local remote_ip
    remote_ip="$(curl -4 -fsS https://checkip.amazonaws.com 2>/dev/null | tr -d '[:space:]' || true)"
    if [ -n "$remote_ip" ]; then
      printf "%s" "$remote_ip"
      return 0
    fi

    remote_ip="$(curl -4 -fsS https://ifconfig.me 2>/dev/null | tr -d '[:space:]' || true)"
    if [ -n "$remote_ip" ]; then
      printf "%s" "$remote_ip"
      return 0
    fi
  fi

  if command -v hostname >/dev/null 2>&1; then
    local host_ip
    host_ip="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
    if [ -n "$host_ip" ]; then
      printf "%s" "$host_ip"
      return 0
    fi
  fi

  if command -v ipconfig >/dev/null 2>&1; then
    local interface_ip
    interface_ip="$(ipconfig getifaddr en0 2>/dev/null || ipconfig getifaddr en1 2>/dev/null || true)"
    if [ -n "$interface_ip" ]; then
      printf "%s" "$interface_ip"
      return 0
    fi
  fi

  return 1
}

detect_docker_gid() {
  if [ -S /var/run/docker.sock ]; then
    local gid
    gid="$(stat -c '%g' /var/run/docker.sock 2>/dev/null || stat -f '%g' /var/run/docker.sock 2>/dev/null || true)"
    if [ -n "$gid" ]; then
      printf "%s" "$gid"
      return 0
    fi
  fi

  if command -v getent >/dev/null 2>&1; then
    local docker_gid
    docker_gid="$(getent group docker 2>/dev/null | cut -d: -f3 || true)"
    if [ -n "$docker_gid" ]; then
      printf "%s" "$docker_gid"
      return 0
    fi
  fi

  return 1
}

if [ ! -f .env ]; then
  cp .env.example .env
fi

current_api_key="$(get_env_var FASTIFY_API_KEY)"
if [ -z "$current_api_key" ] || [ "$current_api_key" = "change-me" ]; then
  upsert_env_var FASTIFY_API_KEY "$(generate_api_key)"
fi

current_public_host="$(get_env_var SERVER_PUBLIC_HOST)"
if [ -z "$current_public_host" ] || [ "$current_public_host" = "0.0.0.0" ]; then
  detected_public_host="$(detect_public_host || true)"
  if [ -n "$detected_public_host" ]; then
    upsert_env_var SERVER_PUBLIC_HOST "$detected_public_host"
  else
    echo "Warning: could not auto-detect SERVER_PUBLIC_HOST; set it manually in .env" >&2
  fi
fi

current_docker_gid="$(get_env_var DOCKER_GID)"
if [ -z "$current_docker_gid" ]; then
  detected_docker_gid="$(detect_docker_gid || true)"
  if [ -n "$detected_docker_gid" ]; then
    upsert_env_var DOCKER_GID "$detected_docker_gid"
  fi
fi

if [ "$MODE" = "env-only" ]; then
  exit 0
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required. Install it from https://docs.astral.sh/uv/" >&2
  exit 1
fi

uv sync
uv run python -m app.main --reload
