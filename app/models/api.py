from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ApiModel(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class Protocol(str, Enum):
    AMNEZIAWG = "amneziawg"
    AMNEZIAWG2 = "amneziawg2"
    XRAY = "xray"


class PeerStatus(str, Enum):
    ACTIVE = "active"
    DISABLED = "disabled"


class TrafficStats(ApiModel):
    received: int
    sent: int


class ClientPeer(ApiModel):
    id: str
    name: str | None
    allowedIps: list[str]
    lastHandshake: int
    traffic: TrafficStats
    endpoint: str | None
    online: bool
    expiresAt: int | None
    status: PeerStatus
    protocol: Protocol


class ClientRecord(ApiModel):
    username: str
    peers: list[ClientPeer]


class CreateClientResult(ApiModel):
    id: str
    config: str
    protocol: Protocol


class ActionResponse(ApiModel):
    message: str


class CreateClientResponse(ActionResponse):
    client: CreateClientResult


class ClientsResponse(ApiModel):
    total: int
    items: list[ClientRecord]


class CreateClientRequest(ApiModel):
    clientName: str
    protocol: Protocol = Protocol.AMNEZIAWG2
    expiresAt: int | None = None


class DeleteClientRequest(ApiModel):
    clientId: str
    protocol: Protocol = Protocol.AMNEZIAWG


class UpdateClientRequest(ApiModel):
    clientId: str
    protocol: Protocol = Protocol.AMNEZIAWG
    expiresAt: int | None = None
    status: PeerStatus | None = None


class ClientsQuery(ApiModel):
    skip: int = Field(default=0, ge=0)
    limit: int = Field(default=100, ge=1, le=100)


class ServerStatusResponse(ApiModel):
    id: str
    region: str
    weight: int
    maxPeers: int
    totalPeers: int
    protocols: list[Protocol]


class ServerLoadDiskStats(ApiModel):
    totalBytes: int
    usedBytes: int
    availableBytes: int
    usedPercent: float


class ServerLoadNetworkStats(ApiModel):
    rxBytes: int
    txBytes: int


class ServerLoadDockerContainerStats(ApiModel):
    name: str
    cpuPercent: float | None
    memUsageBytes: int | None
    memLimitBytes: int | None
    netRxBytes: int | None
    netTxBytes: int | None
    pids: int | None


class ServerLoadDockerStats(ApiModel):
    containers: list[ServerLoadDockerContainerStats]


class ServerLoadResponse(ApiModel):
    timestamp: str
    uptimeSec: float
    loadavg: tuple[float, float, float]
    cpu: dict[str, int]
    memory: dict[str, int]
    disk: ServerLoadDiskStats | None
    network: ServerLoadNetworkStats | None
    docker: ServerLoadDockerStats | None


class ClientTableUserData(ApiModel):
    clientName: str | None = None
    creationDate: str | None = None
    expiresAt: int | None = None
    allowedIp: str | None = None


class ClientTableEntry(ApiModel):
    clientId: str | None = None
    publicKey: str | None = None
    userData: ClientTableUserData | None = None


class AmneziaBackupData(ApiModel):
    wgConfig: str
    presharedKey: str
    serverPublicKey: str
    clients: list[ClientTableEntry]


class XrayBackupData(ApiModel):
    serverConfig: str
    uuid: str
    publicKey: str
    privateKey: str
    shortId: str


class ServerBackupPayload(ApiModel):
    generatedAt: str
    serverId: str | None
    protocols: list[Protocol]
    amnezia: AmneziaBackupData | None = None
    amneziaWg2: AmneziaBackupData | None = None
    xray: XrayBackupData | None = None

    @field_validator("generatedAt")
    @classmethod
    def validate_generated_at(cls, value: str) -> str:
        datetime.fromisoformat(value.replace("Z", "+00:00"))
        return value


class XrayClientEntry(ApiModel):
    id: str | None = None
    flow: str | None = None
    username: str | None = None
    expiresAt: int | None = None


class XrayRealitySettings(ApiModel):
    serverName: str | None = None
    serverNames: list[str] | None = None


class XrayStreamSettings(ApiModel):
    realitySettings: XrayRealitySettings | None = None


class XrayInboundSettings(ApiModel):
    clients: list[XrayClientEntry] | None = None
    clientsDisabled: list[XrayClientEntry] | None = None


class XrayInbound(ApiModel):
    port: int | None = None
    settings: XrayInboundSettings | None = None
    streamSettings: XrayStreamSettings | None = None


class XrayServerConfig(ApiModel):
    inbounds: list[XrayInbound] | None = None

    def to_json(self) -> str:
        return self.model_dump_json(indent=2, exclude_none=False)


class CommandResult(ApiModel):
    stdout: str
    stderr: str


class ParsedMemoryUsage(ApiModel):
    usage: int | None
    limit: int | None


class ParsedNetIo(ApiModel):
    rx: int | None
    tx: int | None


class ServerJsonPayload(ApiModel):
    containers: list[dict[str, Any]]
    defaultContainer: str
    description: str
    dns1: str
    dns2: str
    hostName: str
