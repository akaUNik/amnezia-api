from __future__ import annotations

import logging
from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.models.api import Protocol


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ENV: Literal["development", "preproduction", "production"] = "production"
    FASTIFY_ROUTES: str = "127.0.0.1:4001"
    FASTIFY_API_KEY: str = "change-me"
    SERVER_ID: str | None = None
    SERVER_NAME: str | None = None
    SERVER_REGION: str | None = None
    SERVER_WEIGHT: int = 0
    SERVER_MAX_PEERS: int = 0
    SERVER_PUBLIC_HOST: str | None = None
    PROTOCOLS_ENABLED: str | None = None

    app_name: str = Field(default="Amnezia API")
    app_version: str = Field(default="1.0.0")

    @field_validator("FASTIFY_API_KEY")
    @classmethod
    def validate_api_key(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized or normalized == "change-me":
            raise ValueError("FASTIFY_API_KEY must be set to a non-default value")
        return normalized

    @property
    def bind_host(self) -> str:
        host, _, _ = self.FASTIFY_ROUTES.partition(":")
        if not host:
            raise ValueError("FASTIFY_ROUTES must include a host")
        return host

    @property
    def bind_port(self) -> int:
        _, _, port = self.FASTIFY_ROUTES.partition(":")
        try:
            value = int(port)
        except ValueError as exc:
            raise ValueError("FASTIFY_ROUTES must include a numeric port") from exc
        if value <= 0:
            raise ValueError("FASTIFY_ROUTES port must be positive")
        return value

    @property
    def enabled_protocols(self) -> list[Protocol] | None:
        if not self.PROTOCOLS_ENABLED:
            return None
        values: list[Protocol] = []
        for raw in self.PROTOCOLS_ENABLED.split(","):
            value = raw.strip().lower()
            if not value:
                continue
            try:
                values.append(Protocol(value))
            except ValueError:
                continue
        return values or None


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def configure_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
