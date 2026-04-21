from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class WireguardPaths:
    CLIENTS_TABLE: str
    WG_CONF: str
    SERVER_PUBLIC_KEY: str
    WG_PSK: str


@dataclass(frozen=True)
class WireguardDefaults:
    MTU: str
    KEEPALIVE: str
    TRANSPORT: str


@dataclass(frozen=True)
class WireguardContract:
    DOCKER_CONTAINER: str
    INTERFACE: str
    PATHS: WireguardPaths
    DEFAULTS: WireguardDefaults


@dataclass(frozen=True)
class XrayPaths:
    CONFIG_DIR: str
    SERVER_CONFIG: str
    UUID: str
    PUBLIC_KEY: str
    PRIVATE_KEY: str
    SHORT_ID: str


@dataclass(frozen=True)
class XrayDefaults:
    PORT: str
    SITE: str
    API_PORT: str


@dataclass(frozen=True)
class XrayContract:
    DOCKER_CONTAINER: str
    PATHS: XrayPaths
    DEFAULTS: XrayDefaults


class AppContract:
    AmneziaWG = WireguardContract(
        DOCKER_CONTAINER="amnezia-awg",
        INTERFACE="wg0",
        PATHS=WireguardPaths(
            CLIENTS_TABLE="/opt/amnezia/awg/clientsTable",
            WG_CONF="/opt/amnezia/awg/wg0.conf",
            SERVER_PUBLIC_KEY="/opt/amnezia/awg/wireguard_server_public_key.key",
            WG_PSK="/opt/amnezia/awg/wireguard_psk.key",
        ),
        DEFAULTS=WireguardDefaults(
            MTU="1376",
            KEEPALIVE="25",
            TRANSPORT="udp",
        ),
    )

    AmneziaWG2 = WireguardContract(
        DOCKER_CONTAINER="amnezia-awg2",
        INTERFACE="awg0",
        PATHS=WireguardPaths(
            CLIENTS_TABLE="/opt/amnezia/awg/clientsTable",
            WG_CONF="/opt/amnezia/awg/awg0.conf",
            SERVER_PUBLIC_KEY="/opt/amnezia/awg/wireguard_server_public_key.key",
            WG_PSK="/opt/amnezia/awg/wireguard_psk.key",
        ),
        DEFAULTS=WireguardDefaults(
            MTU="1376",
            KEEPALIVE="25",
            TRANSPORT="udp",
        ),
    )

    Xray = XrayContract(
        DOCKER_CONTAINER="amnezia-xray",
        PATHS=XrayPaths(
            CONFIG_DIR="/opt/amnezia/xray",
            SERVER_CONFIG="/opt/amnezia/xray/server.json",
            UUID="/opt/amnezia/xray/xray_uuid.key",
            PUBLIC_KEY="/opt/amnezia/xray/xray_public.key",
            PRIVATE_KEY="/opt/amnezia/xray/xray_private.key",
            SHORT_ID="/opt/amnezia/xray/xray_short_id.key",
        ),
        DEFAULTS=XrayDefaults(
            PORT="443",
            SITE="max.ru",
            API_PORT="10085",
        ),
    )
