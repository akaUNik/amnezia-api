from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import struct
import zlib
from abc import ABC, abstractmethod
from datetime import datetime
from time import time
from typing import Any

from app.core.errors import APIError
from app.integrations.commands import DockerContainerConnection
from app.integrations.contracts import AppContract, WireguardContract
from app.models.api import (
    AmneziaBackupData,
    ClientPeer,
    ClientRecord,
    ClientTableEntry,
    ClientTableUserData,
    CreateClientResult,
    PeerStatus,
    Protocol,
    ServerJsonPayload,
    TrafficStats,
)

logger = logging.getLogger(__name__)


class WireguardLikeService(ABC):
    def __init__(
        self,
        connection: DockerContainerConnection,
        contract: WireguardContract,
        protocol: Protocol,
        display_name: str,
        keygen_bin: str,
        pubkey_bin: str,
        show_bin: str,
        sync_bin: str,
        quick_bin: str,
    ) -> None:
        self.connection = connection
        self.contract = contract
        self.protocol = protocol
        self.display_name = display_name
        self.keygen_bin = keygen_bin
        self.pubkey_bin = pubkey_bin
        self.show_bin = show_bin
        self.sync_bin = sync_bin
        self.quick_bin = quick_bin

    @property
    @abstractmethod
    def client_template(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def get_server_name(self, base_server_name: str, client_name: str) -> str:
        raise NotImplementedError

    @abstractmethod
    def extract_awg_params(self, config: str) -> dict[str, str]:
        raise NotImplementedError

    def get_peer_allowed_ips(self, config: str, client_id: str) -> str | None:
        sections = config.split("[Peer]")
        for section in sections:
            if not section.strip() or "PublicKey" not in section or client_id not in section:
                continue
            match = re.search(r"AllowedIPs\s*=\s*([^\n]+)", section, re.IGNORECASE)
            return match.group(1).strip() if match else None
        return None

    def update_peer_allowed_ips(
        self,
        config: str,
        client_id: str,
        allowed_ips: str,
    ) -> str:
        sections = config.split("[Peer]")
        changed = False
        updated_sections: list[str] = []

        for section in sections:
            if not section.strip() or "PublicKey" not in section or client_id not in section:
                updated_sections.append(section)
                continue

            changed = True
            if re.search(r"AllowedIPs\s*=", section, re.IGNORECASE):
                updated_sections.append(
                    re.sub(
                        r"AllowedIPs\s*=\s*([^\n]+)",
                        f"AllowedIPs = {allowed_ips}",
                        section,
                        flags=re.IGNORECASE,
                    )
                )
            else:
                updated_sections.append(
                    re.sub(
                        r"PublicKey\s*=\s*([^\n]+)",
                        lambda match: f"{match.group(0)}\nAllowedIPs = {allowed_ips}",
                        section,
                        count=1,
                        flags=re.IGNORECASE,
                    )
                )

        return "".join(updated_sections) if changed else config

    async def export_backup(self) -> AmneziaBackupData:
        paths = self.contract.PATHS
        wg_config, clients, server_public_key_raw, preshared_key_raw = await asyncio.gather(
            self.connection.read_file(paths.WG_CONF),
            self.connection.read_clients_table(paths.CLIENTS_TABLE),
            self.connection.read_file(paths.SERVER_PUBLIC_KEY),
            self.connection.read_file(paths.WG_PSK),
        )
        return AmneziaBackupData(
            wgConfig=wg_config,
            clients=clients,
            serverPublicKey=server_public_key_raw.strip(),
            presharedKey=preshared_key_raw.strip(),
        )

    async def import_backup(self, data: AmneziaBackupData) -> None:
        paths = self.contract.PATHS
        await self.connection.write_file(paths.WG_CONF, data.wgConfig)
        await self.connection.write_clients_table(paths.CLIENTS_TABLE, data.clients)
        await self.connection.write_file(paths.WG_PSK, f"{data.presharedKey.strip()}\n")
        await self.connection.write_file(
            paths.SERVER_PUBLIC_KEY,
            f"{data.serverPublicKey.strip()}\n",
        )
        await self.sync_wg_config()

    async def get_clients(self) -> list[ClientRecord]:
        dump_command = f"{self.show_bin} show {self.contract.INTERFACE} dump"
        dump = (await self.connection.run(dump_command)).stdout
        if not dump:
            return []

        now = int(time())
        peers = [line.strip() for line in dump.splitlines() if line.strip()]
        peers = [
            line
            for line in peers
            if (
                len(line.split("\t")) >= 8
                and (":" in (line.split("\t")[2] or "") or "/" in (line.split("\t")[3] or ""))
            )
        ]

        user_data: dict[str, dict[str, Any]] = {}
        for client in await self.connection.read_clients_table(self.contract.PATHS.CLIENTS_TABLE):
            client_key = client.clientId
            client_name = client.userData.clientName if client.userData else None
            expires_at = client.userData.expiresAt if client.userData else None
            if not client_key or not client_name:
                continue
            name_match = re.match(r"^\s*(.*?)\s*(?:\[(.*)\])?\s*$", client_name)
            user_name = (name_match.group(1) if name_match else client_name).strip()
            peer_name = (name_match.group(2) if name_match and name_match.group(2) else "").strip()
            current = user_data.setdefault(
                client_key,
                {"name": user_name, "peerNames": [], "expiresAt": expires_at},
            )
            if peer_name and peer_name not in current["peerNames"]:
                current["peerNames"].append(peer_name)
            if expires_at:
                current["expiresAt"] = expires_at

        users: dict[str, ClientRecord] = {}
        for peer in peers:
            parts = peer.split("\t")
            client_id = parts[0]
            endpoint = parts[2] if parts[2] != "(none)" else None
            allowed_ips = [item.strip() for item in parts[3].split(",")]
            last_handshake_raw = int(parts[4] or "0")
            last_handshake = (
                last_handshake_raw // 1_000_000_000
                if last_handshake_raw > 1_000_000_000_000
                else last_handshake_raw
            )
            received = int(parts[5] or "0")
            sent = int(parts[6] or "0")
            online = now - last_handshake < 180
            user = user_data.get(client_id, {})
            username = str(user.get("name") or client_id)
            expires_at = user.get("expiresAt")
            is_blocked = len(allowed_ips) == 1 and allowed_ips[0] == "0.0.0.0/32"
            record = users.setdefault(username, ClientRecord(username=username, peers=[]))
            record.peers.append(
                ClientPeer(
                    id=client_id,
                    name=(user.get("peerNames") or [None])[0],
                    allowedIps=allowed_ips,
                    lastHandshake=last_handshake,
                    traffic=TrafficStats(received=received, sent=sent),
                    endpoint=endpoint,
                    online=online,
                    expiresAt=expires_at if isinstance(expires_at, int) else None,
                    status=PeerStatus.DISABLED if is_blocked else PeerStatus.ACTIVE,
                    protocol=self.protocol,
                )
            )
        return list(users.values())

    async def create_client(
        self,
        client_name: str,
        server_name_template: str,
        server_public_host: str,
        max_peers: int,
        expires_at: int | None = None,
    ) -> CreateClientResult:
        if max_peers:
            current_peers = sum(len(client.peers) for client in await self.get_clients())
            if current_peers >= max_peers:
                raise APIError(409)

        client_private_key = (await self.connection.run(f"{self.keygen_bin} genkey")).stdout.strip()
        client_id = (
            await self.connection.run(f"echo '{client_private_key}' | {self.pubkey_bin} pubkey")
        ).stdout.strip()

        config = await self.connection.read_file(self.contract.PATHS.WG_CONF)
        assigned_ip = self.assign_free_ip(config)
        psk = (await self.connection.read_file(self.contract.PATHS.WG_PSK)).strip()
        peer_section = (
            f"\n[Peer]\nPublicKey = {client_id}\nPresharedKey = {psk}\n"
            f"AllowedIPs = {assigned_ip}/32\n"
        )
        new_config = f"{config if config.endswith(chr(10)) else config + chr(10)}{peer_section}"
        await self.connection.write_file(self.contract.PATHS.WG_CONF, new_config)
        await self.sync_wg_config()

        table = await self.connection.read_clients_table(self.contract.PATHS.CLIENTS_TABLE)
        user_data = ClientTableUserData(
            clientName=client_name,
            creationDate=datetime.now().astimezone().strftime("%c %Z"),
            allowedIp=assigned_ip,
            expiresAt=expires_at,
        )
        table.append(ClientTableEntry(clientId=client_id, userData=user_data))
        await self.connection.write_clients_table(self.contract.PATHS.CLIENTS_TABLE, table)

        server_public_key = (
            await self.connection.read_file(self.contract.PATHS.SERVER_PUBLIC_KEY)
        ).strip()
        listen_port_match = re.search(
            r"\[Interface\][\s\S]*?ListenPort\s*=\s*(\d+)",
            config,
            re.IGNORECASE,
        )
        listen_port = listen_port_match.group(1) if listen_port_match else ""
        awg_params = self.extract_awg_params(config)
        primary_dns = (
            await self.connection.run(
                "getent hosts 1.1.1.1 >/dev/null 2>&1 && echo 1.1.1.1 || echo 1.1.1.1"
            )
        ).stdout.strip() or "1.1.1.1"
        secondary_dns = (
            await self.connection.run(
                "getent hosts 1.0.0.1 >/dev/null 2>&1 && echo 1.0.0.1 || echo 1.0.0.1"
            )
        ).stdout.strip() or "1.0.0.1"

        config_text = self.client_template
        replacements = {
            "CLIENT_ADDRESS": assigned_ip,
            "PRIMARY_DNS": primary_dns,
            "SECONDARY_DNS": secondary_dns,
            "CLIENT_PRIVATE_KEY": client_private_key,
            "SERVER_PUBLIC_KEY": server_public_key,
            "PRESHARED_KEY": psk,
            "ENDPOINT_LINE": f"Endpoint = {server_public_host}:{listen_port}\n"
            if server_public_host and listen_port
            else "",
            "KEEPALIVE": self.contract.DEFAULTS.KEEPALIVE,
        }
        for key, value in awg_params.items():
            replacements[key.upper()] = value
        for key, value in replacements.items():
            config_text = config_text.replace(f"${key}", value)

        last_config: dict[str, Any] = {
            **awg_params,
            "allowed_ips": ["0.0.0.0/0", "::/0"],
            "clientId": client_id,
            "client_ip": assigned_ip,
            "client_priv_key": client_private_key,
            "client_pub_key": client_id,
            "config": config_text,
            "hostName": server_public_host,
            "mtu": self.contract.DEFAULTS.MTU,
            "persistent_keep_alive": self.contract.DEFAULTS.KEEPALIVE,
            "port": int(listen_port) if listen_port else None,
            "psk_key": psk,
            "server_pub_key": server_public_key,
        }
        awg_payload: dict[str, Any] = {
            **awg_params,
            "last_config": json.dumps(last_config, ensure_ascii=False, indent=2),
            "port": str(listen_port or ""),
            "transport_proto": self.contract.DEFAULTS.TRANSPORT,
        }
        if self.protocol == Protocol.AMNEZIAWG2:
            awg_payload["protocol_version"] = "2"

        server_json = ServerJsonPayload(
            containers=[
                {
                    "container": self.contract.DOCKER_CONTAINER,
                    "awg": awg_payload,
                }
            ],
            defaultContainer=self.contract.DOCKER_CONTAINER,
            description=self.get_server_name(server_name_template, client_name),
            dns1=primary_dns,
            dns2=secondary_dns,
            hostName=server_public_host,
        )
        return CreateClientResult(
            id=client_id,
            config=self.encode_server_payload(server_json.model_dump()),
            protocol=self.protocol,
        )

    async def update_client(
        self,
        client_id: str,
        expires_at: int | None | object = ...,
        status: PeerStatus | None = None,
    ) -> bool:
        table = await self.connection.read_clients_table(self.contract.PATHS.CLIENTS_TABLE)
        entry = next(
            (item for item in table if ((item.clientId or item.publicKey) or "") == client_id),
            None,
        )
        if not entry:
            return False

        user_data = entry.userData or ClientTableUserData()
        now = int(time())
        if expires_at is not ...:
            user_data.expiresAt = expires_at
        entry.userData = user_data
        await self.connection.write_clients_table(self.contract.PATHS.CLIENTS_TABLE, table)

        config = await self.connection.read_file(self.contract.PATHS.WG_CONF)
        if not config:
            return True

        current_allowed_ips = self.get_peer_allowed_ips(config, client_id)
        if not user_data.allowedIp and current_allowed_ips and current_allowed_ips != "0.0.0.0/32":
            first_ip = current_allowed_ips.split(",")[0].strip()
            user_data.allowedIp = first_ip.split("/")[0] if "/" in first_ip else first_ip
            entry.userData = user_data
            await self.connection.write_clients_table(self.contract.PATHS.CLIENTS_TABLE, table)

        is_expired = isinstance(user_data.expiresAt, int) and user_data.expiresAt <= now
        target_status = status
        if target_status is None and expires_at is not ...:
            target_status = PeerStatus.DISABLED if is_expired else PeerStatus.ACTIVE

        target_allowed_ips: str | None = None
        if target_status == PeerStatus.DISABLED:
            target_allowed_ips = "0.0.0.0/32"
        elif target_status == PeerStatus.ACTIVE and user_data.allowedIp:
            target_allowed_ips = (
                user_data.allowedIp if "/" in user_data.allowedIp else f"{user_data.allowedIp}/32"
            )

        if target_allowed_ips and current_allowed_ips != target_allowed_ips:
            new_config = self.update_peer_allowed_ips(config, client_id, target_allowed_ips)
            if new_config != config:
                await self.connection.write_file(self.contract.PATHS.WG_CONF, new_config)
                await self.sync_wg_config()
        return True

    async def delete_client(self, client_id: str) -> bool:
        table = await self.connection.read_clients_table(self.contract.PATHS.CLIENTS_TABLE)
        before = len(table)
        table = [item for item in table if ((item.clientId or item.publicKey) or "") != client_id]
        if len(table) >= before:
            return False
        await self.connection.write_clients_table(self.contract.PATHS.CLIENTS_TABLE, table)

        config = await self.connection.read_file(self.contract.PATHS.WG_CONF)
        if config:
            sections = config.split("[Peer]")
            kept_sections = [
                section
                for section in sections
                if (not section.strip() or "PublicKey" not in section or client_id not in section)
            ]
            await self.connection.write_file(
                self.contract.PATHS.WG_CONF,
                "[Peer]".join(kept_sections),
            )
            await self.sync_wg_config()
        return True

    async def cleanup_expired_clients(self) -> int:
        now = int(time())
        table = await self.connection.read_clients_table(self.contract.PATHS.CLIENTS_TABLE)
        expired = [
            entry
            for entry in table
            if isinstance(entry.userData.expiresAt if entry.userData else None, int)
            and (entry.userData.expiresAt or 0) <= now
        ]
        if not expired:
            return 0

        config = await self.connection.read_file(self.contract.PATHS.WG_CONF)
        updated_config = config
        updated_table = False
        if config:
            for entry in expired:
                client_id = (entry.clientId or "").strip()
                if not client_id:
                    continue
                user_data = entry.userData or ClientTableUserData()
                current_allowed_ips = self.get_peer_allowed_ips(config, client_id)
                if (
                    not user_data.allowedIp
                    and current_allowed_ips
                    and current_allowed_ips != "0.0.0.0/32"
                ):
                    first_ip = current_allowed_ips.split(",")[0].strip()
                    user_data.allowedIp = first_ip.split("/")[0] if "/" in first_ip else first_ip
                    entry.userData = user_data
                    updated_table = True
                updated_config = self.update_peer_allowed_ips(
                    updated_config,
                    client_id,
                    "0.0.0.0/32",
                )
        if updated_table:
            await self.connection.write_clients_table(self.contract.PATHS.CLIENTS_TABLE, table)
        if config and updated_config != config:
            await self.connection.write_file(self.contract.PATHS.WG_CONF, updated_config)
            await self.sync_wg_config()
        return len(expired)

    async def sync_wg_config(self) -> None:
        await self.connection.run(
            f"{self.sync_bin} syncconf {self.contract.INTERFACE} "
            f"<({self.quick_bin} strip {self.contract.PATHS.WG_CONF})"
        )

    @staticmethod
    def assign_free_ip(config: str) -> str:
        used: set[int] = set()
        prefix_match = re.search(
            r"Address\s*=\s*([0-9]+\.[0-9]+\.[0-9]+)\.\d+",
            config,
            re.IGNORECASE,
        )
        prefix = prefix_match.group(1) if prefix_match else "10.8.1"
        for match in re.finditer(
            r"AllowedIPs\s*=\s*[0-9]+\.[0-9]+\.[0-9]+\.([0-9]+)\s*/32",
            config,
            re.IGNORECASE,
        ):
            used.add(int(match.group(1)))
        for host in range(1, 255):
            if host not in used:
                return f"{prefix}.{host}"
        raise APIError(500, "No free IP addresses available")

    @staticmethod
    def encode_server_payload(server_json: dict[str, Any]) -> str:
        raw_data = json.dumps(server_json, ensure_ascii=False).encode("utf-8")
        header = struct.pack(">I", len(raw_data))
        compressed = zlib.compress(raw_data, level=8)
        payload = base64.urlsafe_b64encode(header + compressed).decode("ascii").rstrip("=")
        return f"vpn://{payload}"


class AmneziaWGService(WireguardLikeService):
    client_template = (
        "[Interface]\n"
        "Address = $CLIENT_ADDRESS/32\n"
        "DNS = $PRIMARY_DNS, $SECONDARY_DNS\n"
        "PrivateKey = $CLIENT_PRIVATE_KEY\n"
        "Jc = $JC\n"
        "Jmin = $JMIN\n"
        "Jmax = $JMAX\n"
        "S1 = $S1\n"
        "S2 = $S2\n"
        "H1 = $H1\n"
        "H2 = $H2\n"
        "H3 = $H3\n"
        "H4 = $H4\n\n"
        "[Peer]\n"
        "PublicKey = $SERVER_PUBLIC_KEY\n"
        "PresharedKey = $PRESHARED_KEY\n"
        "AllowedIPs = 0.0.0.0/0, ::/0\n"
        "$ENDPOINT_LINE"
        "PersistentKeepalive = $KEEPALIVE\n"
    )

    def __init__(self, connection: DockerContainerConnection) -> None:
        super().__init__(
            connection=connection,
            contract=AppContract.AmneziaWG,
            protocol=Protocol.AMNEZIAWG,
            display_name="AmneziaWG",
            keygen_bin="wg",
            pubkey_bin="wg",
            show_bin="wg",
            sync_bin="wg",
            quick_bin="wg-quick",
        )

    def get_server_name(self, base_server_name: str, client_name: str) -> str:
        if re.search(r"\{protocol\}|\{username\}", base_server_name, re.IGNORECASE):
            return base_server_name.replace("{protocol}", "AmneziaWG").replace(
                "{username}", client_name
            )
        return base_server_name or f"{client_name} | AmneziaWG"

    def extract_awg_params(self, config: str) -> dict[str, str]:
        def get_value(key: str) -> str:
            match = re.search(rf"^\s*{key}\s*=\s*([^\s]+)", config, re.MULTILINE)
            return match.group(1) if match else ""

        return {
            "Jc": get_value("Jc"),
            "Jmin": get_value("Jmin"),
            "Jmax": get_value("Jmax"),
            "S1": get_value("S1"),
            "S2": get_value("S2"),
            "H1": get_value("H1"),
            "H2": get_value("H2"),
            "H3": get_value("H3"),
            "H4": get_value("H4"),
        }


class AmneziaWG2Service(WireguardLikeService):
    client_template = (
        "[Interface]\n"
        "Address = $CLIENT_ADDRESS/32\n"
        "DNS = $PRIMARY_DNS, $SECONDARY_DNS\n"
        "PrivateKey = $CLIENT_PRIVATE_KEY\n"
        "Jc = $JC\n"
        "Jmin = $JMIN\n"
        "Jmax = $JMAX\n"
        "S1 = $S1\n"
        "S2 = $S2\n"
        "S3 = $S3\n"
        "S4 = $S4\n"
        "H1 = $H1\n"
        "H2 = $H2\n"
        "H3 = $H3\n"
        "H4 = $H4\n\n"
        "I1 = $I1\n"
        "I2 = $I2\n"
        "I3 = $I3\n"
        "I4 = $I4\n"
        "I5 = $I5\n\n"
        "[Peer]\n"
        "PublicKey = $SERVER_PUBLIC_KEY\n"
        "PresharedKey = $PRESHARED_KEY\n"
        "AllowedIPs = 0.0.0.0/0, ::/0\n"
        "$ENDPOINT_LINE"
        "PersistentKeepalive = $KEEPALIVE\n"
    )

    def __init__(self, connection: DockerContainerConnection) -> None:
        super().__init__(
            connection=connection,
            contract=AppContract.AmneziaWG2,
            protocol=Protocol.AMNEZIAWG2,
            display_name="AmneziaWG2",
            keygen_bin="awg",
            pubkey_bin="awg",
            show_bin="awg",
            sync_bin="awg",
            quick_bin="awg-quick",
        )

    def get_server_name(self, base_server_name: str, client_name: str) -> str:
        if re.search(r"\{protocol\}|\{username\}", base_server_name, re.IGNORECASE):
            return base_server_name.replace("{protocol}", "AmneziaWG2").replace(
                "{username}", client_name
            )
        return base_server_name or f"{client_name} | AmneziaWG2"

    def extract_awg_params(self, config: str) -> dict[str, str]:
        def is_valid_i2_i5(value: str) -> bool:
            return bool(value and "#" not in value and "[Peer]" not in value and value.strip())

        def get_value(key: str) -> str:
            direct_match = re.search(rf"^\s*{key}\s*=\s*(.*?)\s*$", config, re.MULTILINE)
            if direct_match:
                direct = direct_match.group(1)
                if key in {"I2", "I3", "I4", "I5"} and not is_valid_i2_i5(direct):
                    return ""
                return direct
            commented_match = re.search(
                rf"^\s*#\s*{key}\s*=\s*(.*?)\s*$",
                config,
                re.MULTILINE,
            )
            commented = commented_match.group(1).strip() if commented_match else ""
            if key in {"I2", "I3", "I4", "I5"} and not is_valid_i2_i5(commented):
                return ""
            if not commented:
                if key == "S3":
                    return "20"
                if key == "S4":
                    return "23"
                if key == "I1":
                    return (
                        "<r 2><b "
                        "0x858000010001000000000669636c6f756403636f6d0000010001"
                        "c00c000100010000105a00044d583737>"
                    )
            return commented

        return {
            "Jc": get_value("Jc"),
            "Jmin": get_value("Jmin"),
            "Jmax": get_value("Jmax"),
            "S1": get_value("S1"),
            "S2": get_value("S2"),
            "S3": get_value("S3"),
            "S4": get_value("S4"),
            "H1": get_value("H1"),
            "H2": get_value("H2"),
            "H3": get_value("H3"),
            "H4": get_value("H4"),
            "I1": get_value("I1"),
            "I2": get_value("I2"),
            "I3": get_value("I3"),
            "I4": get_value("I4"),
            "I5": get_value("I5"),
        }
