from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import Settings
from app.integrations.commands import CommandExecutionError
from app.models.api import Protocol, ServerBackupPayload
from app.services.server import ServerService


class FakeRunner:
    def __init__(self) -> None:
        self.responses: dict[str, str] = {}
        self.commands: list[str] = []

    async def run(self, command: str, options=None):
        self.commands.append(command)
        if command not in self.responses:
            raise CommandExecutionError(command, "", "missing")
        return type("Result", (), {"stdout": self.responses[command], "stderr": ""})()


class FakeClientsService:
    async def get_clients(self):
        return []

    async def get_enabled_protocols(self):
        return [Protocol.AMNEZIAWG, Protocol.XRAY]

    async def list_running_docker_containers(self):
        return {"amnezia-awg", "amnezia-xray"}


class FakeProtocolService:
    def __init__(self) -> None:
        self.imported = None

    async def export_backup(self):
        return {"dummy": True}

    async def import_backup(self, payload):
        self.imported = payload


@pytest.mark.asyncio
async def test_get_server_load_parses_disk_network_and_docker(monkeypatch) -> None:
    runner = FakeRunner()
    runner.responses["df -kP /"] = (
        "Filesystem 1024-blocks Used Available Capacity Mounted on\n/dev/root 100 40 60 40% /\n"
    )
    awg_stats_command = (
        "docker stats --no-stream --format "
        '"{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.NetIO}}\t{{.PIDs}}" '
        "amnezia-awg"
    )
    xray_stats_command = (
        "docker stats --no-stream --format "
        '"{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.NetIO}}\t{{.PIDs}}" '
        "amnezia-xray"
    )
    net_dev_header = (
        " face |bytes packets errs drop fifo frame compressed multicast|"
        "bytes packets errs drop fifo colls carrier compressed\n"
    )
    runner.responses[awg_stats_command] = "amnezia-awg\t1.5%\t10MiB / 100MiB\t1MiB / 2MiB\t12\n"
    runner.responses[xray_stats_command] = "amnezia-xray\t2.5%\t11MiB / 101MiB\t3MiB / 4MiB\t8\n"

    def fake_read_text(self, encoding="utf-8"):
        return (
            "Inter-|   Receive                                                |  Transmit\n"
            + net_dev_header
            + "eth0: 100 0 0 0 0 0 0 0 200 0 0 0 0 0 0 0\n"
        )

    monkeypatch.setattr(Path, "read_text", fake_read_text)

    service = ServerService(
        settings=Settings(FASTIFY_API_KEY="k", FASTIFY_ROUTES="127.0.0.1:4001"),
        runner=runner,
        clients_service=FakeClientsService(),
        xray_service=FakeProtocolService(),
        amnezia_wg_service=FakeProtocolService(),
        amnezia_wg2_service=FakeProtocolService(),
    )
    payload = await service.get_server_load()
    assert payload.disk.usedPercent == 40
    assert payload.network.rxBytes == 100
    assert payload.docker is not None
    assert len(payload.docker.containers) == 2


@pytest.mark.asyncio
async def test_import_backup_validates_required_sections() -> None:
    awg = FakeProtocolService()
    service = ServerService(
        settings=Settings(FASTIFY_API_KEY="k", FASTIFY_ROUTES="127.0.0.1:4001"),
        runner=FakeRunner(),
        clients_service=FakeClientsService(),
        xray_service=FakeProtocolService(),
        amnezia_wg_service=awg,
        amnezia_wg2_service=FakeProtocolService(),
    )
    payload = ServerBackupPayload(
        generatedAt="2025-01-15T12:34:56Z",
        serverId="server-1",
        protocols=[Protocol.AMNEZIAWG],
        amnezia={
            "wgConfig": "cfg",
            "presharedKey": "psk",
            "serverPublicKey": "pub",
            "clients": [],
        },
    )
    await service.import_backup(payload)
    assert awg.imported is not None
