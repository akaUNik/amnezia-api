from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import struct
import uuid
import zlib
from time import time
from typing import Any

from app.core.errors import APIError
from app.integrations.commands import CommandRunner, DockerContainerConnection, RunOptions
from app.integrations.contracts import AppContract
from app.models.api import (
    ClientPeer,
    ClientRecord,
    CreateClientResult,
    PeerStatus,
    Protocol,
    ServerJsonPayload,
    TrafficStats,
    XrayBackupData,
)

logger = logging.getLogger(__name__)


class XrayService:
    def __init__(
        self,
        connection: DockerContainerConnection,
        runner: CommandRunner,
    ) -> None:
        self.connection = connection
        self.runner = runner

    async def export_backup(self) -> XrayBackupData:
        paths = AppContract.Xray.PATHS
        server_config = await self.connection.read_file(paths.SERVER_CONFIG)
        uuid_raw = await self.connection.read_file(paths.UUID)
        public_key_raw = await self.connection.read_file(paths.PUBLIC_KEY)
        private_key_raw = await self.connection.read_file(paths.PRIVATE_KEY)
        short_id_raw = await self.connection.read_file(paths.SHORT_ID)
        return XrayBackupData(
            serverConfig=server_config,
            uuid=uuid_raw.strip(),
            publicKey=public_key_raw.strip(),
            privateKey=private_key_raw.strip(),
            shortId=short_id_raw.strip(),
        )

    async def import_backup(self, data: XrayBackupData) -> None:
        paths = AppContract.Xray.PATHS
        await self.connection.write_file(paths.SERVER_CONFIG, data.serverConfig)
        await self.connection.write_file(paths.UUID, f"{data.uuid.strip()}\n")
        await self.connection.write_file(paths.PUBLIC_KEY, f"{data.publicKey.strip()}\n")
        await self.connection.write_file(paths.PRIVATE_KEY, f"{data.privateKey.strip()}\n")
        await self.connection.write_file(paths.SHORT_ID, f"{data.shortId.strip()}\n")
        await self.restart_container()

    async def get_clients(self) -> list[ClientRecord]:
        server_config = await self.read_server_config()
        inbounds = self._get_inbounds(server_config)
        if not inbounds:
            return []

        inbound = inbounds[0]
        settings = inbound.get("settings") if isinstance(inbound.get("settings"), dict) else {}
        clients = settings.get("clients") if isinstance(settings.get("clients"), list) else []
        clients_disabled = (
            settings.get("clientsDisabled")
            if isinstance(settings.get("clientsDisabled"), list)
            else []
        )

        peer_entries: list[tuple[str, ClientPeer]] = []
        for index, client in enumerate(clients):
            if not isinstance(client, dict):
                continue
            client_id = str(client.get("id") or f"xray-client-{index + 1}").strip()
            username = str(client.get("username") or client_id).strip()
            expires_at = client.get("expiresAt")
            traffic = await self.get_user_traffic_stats(client_id)
            peer_entries.append(
                (
                    username,
                    ClientPeer(
                        id=client_id,
                        name=None,
                        allowedIps=[],
                        lastHandshake=0,
                        traffic=TrafficStats(
                            received=traffic["received"] if traffic else 0,
                            sent=traffic["sent"] if traffic else 0,
                        ),
                        endpoint=None,
                        online=False,
                        expiresAt=expires_at if isinstance(expires_at, int) else None,
                        status=PeerStatus.ACTIVE,
                        protocol=Protocol.XRAY,
                    ),
                )
            )

        for index, client in enumerate(clients_disabled):
            if not isinstance(client, dict):
                continue
            client_id = str(client.get("id") or f"xray-disabled-{index + 1}").strip()
            username = str(client.get("username") or client_id).strip()
            expires_at = client.get("expiresAt")
            peer_entries.append(
                (
                    username,
                    ClientPeer(
                        id=client_id,
                        name=None,
                        allowedIps=[],
                        lastHandshake=0,
                        traffic=TrafficStats(received=0, sent=0),
                        endpoint=None,
                        online=False,
                        expiresAt=expires_at if isinstance(expires_at, int) else None,
                        status=PeerStatus.DISABLED,
                        protocol=Protocol.XRAY,
                    ),
                )
            )

        users: dict[str, ClientRecord] = {}
        for username, peer in peer_entries:
            record = users.setdefault(username, ClientRecord(username=username, peers=[]))
            record.peers.append(peer)
        return list(users.values())

    async def create_client(
        self,
        client_name: str,
        server_name_template: str,
        server_public_host: str,
        expires_at: int | None = None,
    ) -> CreateClientResult:
        client_id = str(uuid.uuid4())
        server_config = await self.read_server_config()
        inbounds = self._get_inbounds(server_config)
        if not inbounds:
            raise APIError(500)
        inbound = inbounds[0]
        settings = inbound.get("settings") if isinstance(inbound.get("settings"), dict) else None
        if settings is None:
            raise APIError(500)
        clients = settings.get("clients") if isinstance(settings.get("clients"), list) else []
        if any(isinstance(client, dict) and client.get("id") == client_id for client in clients):
            raise APIError(409)

        clients.append(
            {
                "id": client_id,
                "flow": "xtls-rprx-vision",
                "username": client_name,
                "expiresAt": expires_at,
            }
        )
        settings["clients"] = clients
        inbound["settings"] = settings
        inbounds[0] = inbound
        server_config["inbounds"] = inbounds
        await self.write_server_config(server_config)
        await self.restart_container()

        xray_port = (
            inbound.get("port")
            if isinstance(inbound.get("port"), int)
            else int(AppContract.Xray.DEFAULTS.PORT)
        )
        site_name = (
            inbound.get("streamSettings", {})
            .get("realitySettings", {})
            .get("serverNames", [AppContract.Xray.DEFAULTS.SITE])[0]
            if isinstance(inbound.get("streamSettings"), dict)
            else AppContract.Xray.DEFAULTS.SITE
        )
        public_key = (await self.connection.read_file(AppContract.Xray.PATHS.PUBLIC_KEY)).strip()
        short_id = (await self.connection.read_file(AppContract.Xray.PATHS.SHORT_ID)).strip()
        if not public_key or not short_id:
            raise APIError(500)

        xray_config_string = json.dumps(
            {
                "log": {"loglevel": "error"},
                "inbounds": [
                    {
                        "listen": "127.0.0.1",
                        "port": 10808,
                        "protocol": "socks",
                        "settings": {"udp": True},
                    }
                ],
                "outbounds": [
                    {
                        "protocol": "vless",
                        "settings": {
                            "vnext": [
                                {
                                    "address": server_public_host or AppContract.Xray.DEFAULTS.SITE,
                                    "port": xray_port,
                                    "users": [
                                        {
                                            "id": client_id,
                                            "flow": "xtls-rprx-vision",
                                            "encryption": "none",
                                        }
                                    ],
                                }
                            ]
                        },
                        "streamSettings": {
                            "network": "tcp",
                            "security": "reality",
                            "realitySettings": {
                                "fingerprint": "chrome",
                                "serverName": site_name,
                                "publicKey": public_key,
                                "shortId": short_id,
                                "spiderX": "",
                            },
                        },
                    }
                ],
            },
            ensure_ascii=False,
            indent=2,
        )

        dns1 = (
            await self.connection.run(
                "getent hosts 1.1.1.1 >/dev/null 2>&1 && echo 1.1.1.1 || echo 1.1.1.1"
            )
        ).stdout.strip() or "1.1.1.1"
        dns2 = (
            await self.connection.run(
                "getent hosts 1.0.0.1 >/dev/null 2>&1 && echo 1.0.0.1 || echo 1.0.0.1"
            )
        ).stdout.strip() or "1.0.0.1"

        description = server_name_template or f"{client_name} | Xray"
        if re.search(r"\{protocol\}|\{username\}", server_name_template, re.IGNORECASE):
            description = server_name_template.replace("{protocol}", "Xray").replace(
                "{username}", client_name
            )

        server_json = ServerJsonPayload(
            containers=[
                {
                    "container": AppContract.Xray.DOCKER_CONTAINER,
                    "xray": {
                        "last_config": xray_config_string,
                        "port": xray_port,
                        "site": site_name,
                        "transport_proto": "tcp",
                    },
                }
            ],
            defaultContainer=AppContract.Xray.DOCKER_CONTAINER,
            description=description,
            dns1=dns1,
            dns2=dns2,
            hostName=server_public_host,
        )
        return CreateClientResult(
            id=client_id,
            config=self.encode_payload(server_json.model_dump()),
            protocol=Protocol.XRAY,
        )

    async def update_client(
        self,
        client_id: str,
        expires_at: int | None | object = ...,
        status: PeerStatus | None = None,
    ) -> bool:
        server_config = await self.read_server_config()
        inbounds = self._get_inbounds(server_config)
        if not inbounds:
            raise APIError(500)
        inbound = inbounds[0]
        settings = inbound.get("settings") if isinstance(inbound.get("settings"), dict) else None
        if settings is None:
            raise APIError(500)

        clients = settings.get("clients") if isinstance(settings.get("clients"), list) else []
        clients_disabled = (
            settings.get("clientsDisabled")
            if isinstance(settings.get("clientsDisabled"), list)
            else []
        )
        now = int(time())
        expires_value = None if expires_at is ... else expires_at
        is_expired = isinstance(expires_value, int) and expires_value <= now
        target_status = status
        if target_status is None and expires_at is not ...:
            target_status = PeerStatus.DISABLED if is_expired else PeerStatus.ACTIVE

        active_index = next(
            (
                index
                for index, client in enumerate(clients)
                if isinstance(client, dict) and client.get("id") == client_id
            ),
            -1,
        )
        disabled_index = next(
            (
                index
                for index, client in enumerate(clients_disabled)
                if isinstance(client, dict) and client.get("id") == client_id
            ),
            -1,
        )
        if active_index < 0 and disabled_index < 0:
            return False

        if active_index >= 0:
            updated = {**clients[active_index]}
            if expires_at is not ...:
                updated["expiresAt"] = expires_value
            if target_status == PeerStatus.DISABLED:
                clients.pop(active_index)
                clients_disabled.append(updated)
            else:
                clients[active_index] = updated
        else:
            updated = {**clients_disabled[disabled_index]}
            if expires_at is not ...:
                updated["expiresAt"] = expires_value
            if target_status == PeerStatus.ACTIVE:
                clients_disabled.pop(disabled_index)
                clients.append(updated)
            else:
                clients_disabled[disabled_index] = updated

        settings["clients"] = clients
        settings["clientsDisabled"] = clients_disabled
        inbound["settings"] = settings
        inbounds[0] = inbound
        server_config["inbounds"] = inbounds
        await self.write_server_config(server_config)
        await self.restart_container()
        return True

    async def delete_client(self, client_id: str) -> bool:
        server_config = await self.read_server_config()
        inbounds = self._get_inbounds(server_config)
        if not inbounds:
            raise APIError(500)
        inbound = inbounds[0]
        settings = inbound.get("settings") if isinstance(inbound.get("settings"), dict) else None
        if settings is None or not isinstance(settings.get("clients"), list):
            raise APIError(500)

        clients = settings["clients"]
        initial_length = len(clients)
        settings["clients"] = [
            client
            for client in clients
            if not (isinstance(client, dict) and client.get("id") == client_id)
        ]
        if len(settings["clients"]) == initial_length:
            return False

        inbound["settings"] = settings
        inbounds[0] = inbound
        server_config["inbounds"] = inbounds
        await self.write_server_config(server_config)
        await self.restart_container()
        return True

    async def cleanup_expired_clients(self) -> int:
        now = int(time())
        server_config = await self.read_server_config()
        inbounds = self._get_inbounds(server_config)
        if not inbounds:
            return 0
        inbound = inbounds[0]
        settings = inbound.get("settings") if isinstance(inbound.get("settings"), dict) else {}
        clients = settings.get("clients") if isinstance(settings.get("clients"), list) else []
        clients_disabled = (
            settings.get("clientsDisabled")
            if isinstance(settings.get("clientsDisabled"), list)
            else []
        )
        if not clients:
            return 0

        def is_expired(client: dict[str, Any]) -> bool:
            expires_at = client.get("expiresAt")
            return isinstance(expires_at, int) and expires_at > 0 and expires_at <= now

        expired = [client for client in clients if isinstance(client, dict) and is_expired(client)]
        kept = [
            client for client in clients if not (isinstance(client, dict) and is_expired(client))
        ]
        if not expired:
            return 0

        settings["clients"] = kept
        settings["clientsDisabled"] = [*clients_disabled, *expired]
        inbound["settings"] = settings
        inbounds[0] = inbound
        server_config["inbounds"] = inbounds
        await self.write_server_config(server_config)
        await self.restart_container()
        return len(expired)

    async def get_user_traffic_stats(self, client_id: str) -> dict[str, int] | None:
        server_addr = f"127.0.0.1:{AppContract.Xray.DEFAULTS.API_PORT}"
        escaped_id = client_id.replace('"', '\\"')
        uplink_cmd = (
            f"xray api stats -server={server_addr} "
            f'-name "user>>>{escaped_id}>>>traffic>>>uplink" '
            "-reset=false || true"
        )
        downlink_cmd = (
            f"xray api stats -server={server_addr} "
            f'-name "user>>>{escaped_id}>>>traffic>>>downlink" '
            "-reset=false || true"
        )
        try:
            up, down = await asyncio.gather(
                self.connection.run(uplink_cmd, RunOptions(timeout_ms=2000)),
                self.connection.run(downlink_cmd, RunOptions(timeout_ms=2000)),
            )
        except Exception:
            return None

        def parse_value(output: str) -> int:
            match = re.search(r'"value"\s*:\s*"?(\d+)"?', output)
            return int(match.group(1)) if match else 0

        return {
            "sent": parse_value(up.stdout),
            "received": parse_value(down.stdout),
        }

    async def read_server_config(self) -> dict[str, Any]:
        raw = await self.connection.read_file(AppContract.Xray.PATHS.SERVER_CONFIG)
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise APIError(500) from exc
        return parsed if isinstance(parsed, dict) else {}

    async def write_server_config(self, payload: dict[str, Any]) -> None:
        await self.connection.write_file(
            AppContract.Xray.PATHS.SERVER_CONFIG,
            json.dumps(payload, ensure_ascii=False, indent=2),
        )

    async def restart_container(self) -> None:
        await self.runner.run(f"docker restart {AppContract.Xray.DOCKER_CONTAINER}")

    @staticmethod
    def _get_inbounds(server_config: dict[str, Any]) -> list[dict[str, Any]]:
        inbounds = server_config.get("inbounds")
        if isinstance(inbounds, list):
            return [item for item in inbounds if isinstance(item, dict)]
        return []

    @staticmethod
    def encode_payload(server_json: dict[str, Any]) -> str:
        raw_data = json.dumps(server_json, ensure_ascii=False).encode("utf-8")
        header = struct.pack(">I", len(raw_data))
        compressed = zlib.compress(raw_data, level=8)
        payload = base64.urlsafe_b64encode(header + compressed).decode("ascii").rstrip("=")
        return f"vpn://{payload}"
