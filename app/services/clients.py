from __future__ import annotations

import logging

from app.core.config import Settings
from app.core.errors import APIError
from app.core.messages import NO_PROTOCOLS_AVAILABLE, SERVER_PUBLIC_HOST_REQUIRED
from app.integrations.commands import CommandExecutionError, CommandRunner
from app.integrations.contracts import AppContract
from app.models.api import (
    ClientRecord,
    CreateClientResult,
    PeerStatus,
    Protocol,
)
from app.services.wireguard import AmneziaWG2Service, AmneziaWGService
from app.services.xray import XrayService

logger = logging.getLogger(__name__)


class ClientsService:
    def __init__(
        self,
        settings: Settings,
        runner: CommandRunner,
        xray_service: XrayService,
        amnezia_wg_service: AmneziaWGService,
        amnezia_wg2_service: AmneziaWG2Service,
    ) -> None:
        self.settings = settings
        self.runner = runner
        self.xray_service = xray_service
        self.amnezia_wg_service = amnezia_wg_service
        self.amnezia_wg2_service = amnezia_wg2_service

    async def get_enabled_protocols(self) -> list[Protocol]:
        if self.settings.enabled_protocols:
            return self.settings.enabled_protocols

        enabled: list[Protocol] = []
        running = await self.list_running_docker_containers()
        if AppContract.AmneziaWG.DOCKER_CONTAINER in running:
            enabled.append(Protocol.AMNEZIAWG)
        if AppContract.AmneziaWG2.DOCKER_CONTAINER in running:
            enabled.append(Protocol.AMNEZIAWG2)
        if AppContract.Xray.DOCKER_CONTAINER in running:
            enabled.append(Protocol.XRAY)
        return enabled

    async def ensure_protocol_enabled(self, protocol: Protocol) -> None:
        if protocol not in await self.get_enabled_protocols():
            raise APIError(400)

    def get_service_by_protocol(
        self,
        protocol: Protocol,
    ) -> AmneziaWGService | AmneziaWG2Service | XrayService:
        if protocol == Protocol.AMNEZIAWG:
            return self.amnezia_wg_service
        if protocol == Protocol.AMNEZIAWG2:
            return self.amnezia_wg2_service
        if protocol == Protocol.XRAY:
            return self.xray_service
        raise APIError(501)

    def require_server_public_host(self) -> str:
        host = (self.settings.SERVER_PUBLIC_HOST or "").strip()
        if not host or host == "0.0.0.0":
            raise APIError(503, SERVER_PUBLIC_HOST_REQUIRED)
        return host

    async def get_clients(self) -> list[ClientRecord]:
        enabled = await self.get_enabled_protocols()
        if not enabled:
            raise APIError(503, NO_PROTOCOLS_AVAILABLE)

        clients: dict[str, ClientRecord] = {}
        for protocol in enabled:
            service = self.get_service_by_protocol(protocol)
            service_clients = await service.get_clients()
            for client in service_clients:
                normalized_peers = [
                    peer.model_copy(update={"protocol": peer.protocol or protocol})
                    for peer in client.peers
                ]
                existing = clients.get(client.username)
                if existing:
                    existing.peers.extend(normalized_peers)
                else:
                    clients[client.username] = ClientRecord(
                        username=client.username,
                        peers=normalized_peers,
                    )
        return list(clients.values())

    async def create_client(
        self,
        client_name: str,
        protocol: Protocol,
        expires_at: int | None = None,
    ) -> CreateClientResult:
        await self.ensure_protocol_enabled(protocol)
        service = self.get_service_by_protocol(protocol)
        server_public_host = self.require_server_public_host()
        if protocol == Protocol.XRAY:
            return await service.create_client(
                client_name=client_name,
                server_name_template=self.settings.SERVER_NAME or "",
                server_public_host=server_public_host,
                expires_at=expires_at,
            )
        return await service.create_client(
            client_name=client_name,
            server_name_template=self.settings.SERVER_NAME or "",
            server_public_host=server_public_host,
            max_peers=self.settings.SERVER_MAX_PEERS,
            expires_at=expires_at,
        )

    async def delete_client(self, client_id: str, protocol: Protocol) -> None:
        await self.ensure_protocol_enabled(protocol)
        service = self.get_service_by_protocol(protocol)
        ok = await service.delete_client(client_id)
        if not ok:
            raise APIError(404)

    async def update_client(
        self,
        client_id: str,
        protocol: Protocol,
        expires_at: int | None | object = ...,
        status: PeerStatus | None = None,
    ) -> None:
        await self.ensure_protocol_enabled(protocol)
        service = self.get_service_by_protocol(protocol)
        ok = await service.update_client(
            client_id=client_id,
            expires_at=expires_at,
            status=status,
        )
        if not ok:
            raise APIError(404)

    async def cleanup_expired_clients(self) -> int:
        enabled = await self.get_enabled_protocols()
        removed = 0
        if Protocol.AMNEZIAWG in enabled:
            try:
                removed += await self.amnezia_wg_service.cleanup_expired_clients()
            except Exception:
                logger.warning("AmneziaWG is unavailable, skipping expired client cleanup")
        if Protocol.AMNEZIAWG2 in enabled:
            try:
                removed += await self.amnezia_wg2_service.cleanup_expired_clients()
            except Exception:
                logger.warning("AmneziaWG2 is unavailable, skipping expired client cleanup")
        if Protocol.XRAY in enabled:
            try:
                removed += await self.xray_service.cleanup_expired_clients()
            except Exception:
                logger.warning("Xray is unavailable, skipping expired client cleanup")
        return removed

    async def list_running_docker_containers(self) -> set[str]:
        try:
            result = await self.runner.run("docker ps --format '{{.Names}}'")
        except CommandExecutionError:
            return set()
        return {line.strip() for line in result.stdout.splitlines() if line.strip()}
