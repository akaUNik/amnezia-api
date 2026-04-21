from __future__ import annotations

import pytest

from app.core.config import Settings
from app.core.errors import APIError
from app.integrations.commands import CommandExecutionError
from app.models.api import ClientPeer, ClientRecord, PeerStatus, Protocol, TrafficStats
from app.services.clients import ClientsService


class FakeRunner:
    def __init__(self, stdout: str = "") -> None:
        self.stdout = stdout
        self.commands: list[str] = []
        self.fail = False

    async def run(self, command: str):
        self.commands.append(command)
        if self.fail:
            raise CommandExecutionError(command, "", "docker unavailable")
        return type("Result", (), {"stdout": self.stdout, "stderr": ""})()


class FakeProtocolService:
    def __init__(
        self,
        clients: list[ClientRecord] | None = None,
        cleanup_result: int = 0,
    ) -> None:
        self.clients = clients or []
        self.cleanup_result = cleanup_result
        self.raise_cleanup = False

    async def get_clients(self) -> list[ClientRecord]:
        return self.clients

    async def cleanup_expired_clients(self) -> int:
        if self.raise_cleanup:
            raise RuntimeError("boom")
        return self.cleanup_result


@pytest.mark.asyncio
async def test_enabled_protocols_auto_detect_from_docker_ps() -> None:
    runner = FakeRunner("amnezia-awg\namnezia-xray\n")
    service = ClientsService(
        settings=Settings(
            FASTIFY_API_KEY="k",
            FASTIFY_ROUTES="127.0.0.1:4001",
            PROTOCOLS_ENABLED="",
        ),
        runner=runner,
        xray_service=FakeProtocolService(),
        amnezia_wg_service=FakeProtocolService(),
        amnezia_wg2_service=FakeProtocolService(),
    )
    assert await service.get_enabled_protocols() == [Protocol.AMNEZIAWG, Protocol.XRAY]


@pytest.mark.asyncio
async def test_get_clients_aggregates_peers_by_username() -> None:
    runner = FakeRunner()
    awg_client = ClientRecord(
        username="alice",
        peers=[
            ClientPeer(
                id="a",
                name=None,
                allowedIps=["10.0.0.1/32"],
                lastHandshake=0,
                traffic=TrafficStats(received=1, sent=2),
                endpoint=None,
                online=False,
                expiresAt=None,
                status=PeerStatus.ACTIVE,
                protocol=Protocol.AMNEZIAWG,
            )
        ],
    )
    xray_client = ClientRecord(
        username="alice",
        peers=[
            ClientPeer(
                id="b",
                name=None,
                allowedIps=[],
                lastHandshake=0,
                traffic=TrafficStats(received=3, sent=4),
                endpoint=None,
                online=False,
                expiresAt=None,
                status=PeerStatus.ACTIVE,
                protocol=Protocol.XRAY,
            )
        ],
    )
    service = ClientsService(
        settings=Settings(
            FASTIFY_API_KEY="k",
            FASTIFY_ROUTES="127.0.0.1:4001",
            PROTOCOLS_ENABLED="amneziawg,xray",
        ),
        runner=runner,
        xray_service=FakeProtocolService([xray_client]),
        amnezia_wg_service=FakeProtocolService([awg_client]),
        amnezia_wg2_service=FakeProtocolService(),
    )
    clients = await service.get_clients()
    assert len(clients) == 1
    assert len(clients[0].peers) == 2


@pytest.mark.asyncio
async def test_cleanup_skips_unavailable_protocols() -> None:
    runner = FakeRunner()
    awg = FakeProtocolService(cleanup_result=2)
    awg2 = FakeProtocolService(cleanup_result=3)
    xray = FakeProtocolService(cleanup_result=5)
    awg2.raise_cleanup = True
    service = ClientsService(
        settings=Settings(
            FASTIFY_API_KEY="k",
            FASTIFY_ROUTES="127.0.0.1:4001",
            PROTOCOLS_ENABLED="amneziawg,amneziawg2,xray",
        ),
        runner=runner,
        xray_service=xray,
        amnezia_wg_service=awg,
        amnezia_wg2_service=awg2,
    )
    assert await service.cleanup_expired_clients() == 7


@pytest.mark.asyncio
async def test_ensure_protocol_enabled_rejects_disabled_protocol() -> None:
    runner = FakeRunner()
    service = ClientsService(
        settings=Settings(
            FASTIFY_API_KEY="k",
            FASTIFY_ROUTES="127.0.0.1:4001",
            PROTOCOLS_ENABLED="xray",
        ),
        runner=runner,
        xray_service=FakeProtocolService(),
        amnezia_wg_service=FakeProtocolService(),
        amnezia_wg2_service=FakeProtocolService(),
    )
    with pytest.raises(APIError) as exc_info:
        await service.ensure_protocol_enabled(Protocol.AMNEZIAWG)
    assert exc_info.value.status_code == 400
