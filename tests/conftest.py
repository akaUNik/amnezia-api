from __future__ import annotations

from collections.abc import Generator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.models.api import (
    ClientRecord,
    CreateClientResult,
    Protocol,
    ServerBackupPayload,
    ServerLoadResponse,
    ServerStatusResponse,
)
from app.services.container import AppServices


class FakeClientsService:
    def __init__(self) -> None:
        self.created_with: dict[str, Any] | None = None
        self.updated_with: dict[str, Any] | None = None
        self.deleted_with: dict[str, Any] | None = None
        self.clients: list[ClientRecord] = []
        self.cleanup_calls = 0

    async def get_clients(self) -> list[ClientRecord]:
        return self.clients

    async def create_client(
        self,
        client_name: str,
        protocol: Protocol,
        expires_at: int | None = None,
    ) -> CreateClientResult:
        self.created_with = {
            "client_name": client_name,
            "protocol": protocol,
            "expires_at": expires_at,
        }
        return CreateClientResult(
            id="client-id",
            config="vpn://config",
            protocol=protocol,
        )

    async def update_client(self, **kwargs: Any) -> None:
        self.updated_with = kwargs

    async def delete_client(self, **kwargs: Any) -> None:
        self.deleted_with = kwargs

    async def cleanup_expired_clients(self) -> int:
        self.cleanup_calls += 1
        return 0

    async def get_enabled_protocols(self) -> list[Protocol]:
        return [Protocol.AMNEZIAWG, Protocol.XRAY]


class FakeServerService:
    async def get_server_status(self) -> ServerStatusResponse:
        return ServerStatusResponse(
            id="server-1",
            region="test-region",
            weight=100,
            maxPeers=200,
            totalPeers=1,
            protocols=[Protocol.AMNEZIAWG],
        )

    async def get_server_load(self) -> ServerLoadResponse:
        return ServerLoadResponse(
            timestamp="2025-01-15T12:34:56Z",
            uptimeSec=86400,
            loadavg=(0.1, 0.2, 0.3),
            cpu={"cores": 2},
            memory={"totalBytes": 1024, "freeBytes": 512, "usedBytes": 512},
            disk=None,
            network=None,
            docker=None,
        )

    async def export_backup(self) -> ServerBackupPayload:
        return ServerBackupPayload(
            generatedAt="2025-01-15T12:34:56Z",
            serverId="server-1",
            protocols=[Protocol.AMNEZIAWG],
        )

    async def import_backup(self, payload: ServerBackupPayload) -> None:
        self.imported = payload

    async def reboot_server(self) -> None:
        self.rebooted = True


@pytest.fixture
def settings() -> Settings:
    return Settings(
        FASTIFY_API_KEY="test-key",
        FASTIFY_ROUTES="127.0.0.1:4001",
        ENV="development",
    )


@pytest.fixture
def app_services(settings: Settings) -> AppServices:
    return AppServices(
        settings=settings,
        runner=None,
        clients_service=FakeClientsService(),
        server_service=FakeServerService(),
        amnezia_wg_service=None,
        amnezia_wg2_service=None,
        xray_service=None,
    )


@pytest.fixture
def client(app_services: AppServices) -> Generator[TestClient, None, None]:
    app = create_app(settings=app_services.settings, app_services=app_services)
    with TestClient(app) as test_client:
        yield test_client
