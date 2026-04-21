from __future__ import annotations

import json

import pytest

from app.models.api import ClientTableEntry, ClientTableUserData, PeerStatus
from app.services.wireguard import AmneziaWG2Service, AmneziaWGService
from app.services.xray import XrayService


class FakeConnection:
    def __init__(self) -> None:
        self.files: dict[str, str] = {}
        self.tables: dict[str, list[ClientTableEntry]] = {}
        self.commands: list[str] = []

    async def run(self, command: str, options=None):
        self.commands.append(command)
        if "wg genkey" in command:
            return type("Result", (), {"stdout": "private\n", "stderr": ""})()
        if "echo 'private' | wg pubkey" in command:
            return type("Result", (), {"stdout": "public\n", "stderr": ""})()
        if "awg genkey" in command:
            return type("Result", (), {"stdout": "private2\n", "stderr": ""})()
        if "echo 'private2' | awg pubkey" in command:
            return type("Result", (), {"stdout": "public2\n", "stderr": ""})()
        if "getent hosts 1.1.1.1" in command:
            return type("Result", (), {"stdout": "1.1.1.1\n", "stderr": ""})()
        if "getent hosts 1.0.0.1" in command:
            return type("Result", (), {"stdout": "1.0.0.1\n", "stderr": ""})()
        return type("Result", (), {"stdout": "", "stderr": ""})()

    async def read_file(self, path: str) -> str:
        return self.files.get(path, "")

    async def write_file(self, path: str, content: str) -> None:
        self.files[path] = content

    async def read_clients_table(self, path: str):
        return list(self.tables.get(path, []))

    async def write_clients_table(self, path: str, table):
        self.tables[path] = list(table)


class FakeRunner:
    def __init__(self) -> None:
        self.commands: list[str] = []

    async def run(self, command: str, options=None):
        self.commands.append(command)
        return type("Result", (), {"stdout": "", "stderr": ""})()


@pytest.mark.asyncio
async def test_amneziawg_update_disables_client_by_rewriting_allowed_ips() -> None:
    connection = FakeConnection()
    service = AmneziaWGService(connection)
    path = service.contract.PATHS
    connection.files[path.WG_CONF] = (
        "[Interface]\nAddress = 10.8.1.1/24\nListenPort = 51820\n"
        "[Peer]\nPublicKey = peer1\nAllowedIPs = 10.8.1.5/32\n"
    )
    connection.tables[path.CLIENTS_TABLE] = [
        ClientTableEntry(
            clientId="peer1",
            userData=ClientTableUserData(clientName="alice", allowedIp="10.8.1.5"),
        )
    ]
    ok = await service.update_client("peer1", status=PeerStatus.DISABLED)
    assert ok is True
    assert "0.0.0.0/32" in connection.files[path.WG_CONF]


@pytest.mark.asyncio
async def test_amneziawg2_create_client_returns_vpn_config() -> None:
    connection = FakeConnection()
    service = AmneziaWG2Service(connection)
    path = service.contract.PATHS
    connection.files[path.WG_CONF] = (
        "[Interface]\nAddress = 10.8.1.1/24\nListenPort = 51820\n"
        "Jc = 1\nJmin = 2\nJmax = 3\nS1 = 4\nS2 = 5\n# S3 = 20\n# S4 = 23\n"
        "H1 = 6\nH2 = 7\nH3 = 8\nH4 = 9\n# I1 = <value>\n"
    )
    connection.files[path.WG_PSK] = "psk"
    connection.files[path.SERVER_PUBLIC_KEY] = "server-key"
    connection.tables[path.CLIENTS_TABLE] = []
    result = await service.create_client(
        client_name="alice",
        server_name_template="VPN for {username} via {protocol}",
        server_public_host="vpn.example.com",
        max_peers=100,
    )
    assert result.protocol.value == "amneziawg2"
    assert result.config.startswith("vpn://")


@pytest.mark.asyncio
async def test_xray_cleanup_moves_expired_clients_to_disabled() -> None:
    connection = FakeConnection()
    runner = FakeRunner()
    service = XrayService(connection, runner)
    connection.files["/opt/amnezia/xray/server.json"] = json.dumps(
        {
            "inbounds": [
                {
                    "settings": {
                        "clients": [{"id": "c1", "expiresAt": 1}],
                        "clientsDisabled": [],
                    }
                }
            ]
        }
    )
    removed = await service.cleanup_expired_clients()
    assert removed == 1
    saved = json.loads(connection.files["/opt/amnezia/xray/server.json"])
    assert saved["inbounds"][0]["settings"]["clients"] == []
    assert saved["inbounds"][0]["settings"]["clientsDisabled"][0]["id"] == "c1"
    assert runner.commands == ["docker restart amnezia-xray"]
