from __future__ import annotations

from dataclasses import dataclass

from app.core.config import Settings
from app.integrations.commands import CommandRunner, DockerContainerConnection
from app.integrations.contracts import AppContract
from app.services.clients import ClientsService
from app.services.server import ServerService
from app.services.wireguard import AmneziaWG2Service, AmneziaWGService
from app.services.xray import XrayService


@dataclass
class AppServices:
    settings: Settings
    runner: CommandRunner
    clients_service: ClientsService
    server_service: ServerService
    amnezia_wg_service: AmneziaWGService
    amnezia_wg2_service: AmneziaWG2Service
    xray_service: XrayService
    scheduler: object | None = None


def build_app_services(settings: Settings) -> AppServices:
    runner = CommandRunner()
    amnezia_connection = DockerContainerConnection(
        runner,
        AppContract.AmneziaWG.DOCKER_CONTAINER,
    )
    amnezia_wg2_connection = DockerContainerConnection(
        runner,
        AppContract.AmneziaWG2.DOCKER_CONTAINER,
    )
    xray_connection = DockerContainerConnection(runner, AppContract.Xray.DOCKER_CONTAINER)

    amnezia_wg_service = AmneziaWGService(amnezia_connection)
    amnezia_wg2_service = AmneziaWG2Service(amnezia_wg2_connection)
    xray_service = XrayService(xray_connection, runner)
    clients_service = ClientsService(
        settings=settings,
        runner=runner,
        xray_service=xray_service,
        amnezia_wg_service=amnezia_wg_service,
        amnezia_wg2_service=amnezia_wg2_service,
    )
    server_service = ServerService(
        settings=settings,
        runner=runner,
        clients_service=clients_service,
        xray_service=xray_service,
        amnezia_wg_service=amnezia_wg_service,
        amnezia_wg2_service=amnezia_wg2_service,
    )
    return AppServices(
        settings=settings,
        runner=runner,
        clients_service=clients_service,
        server_service=server_service,
        amnezia_wg_service=amnezia_wg_service,
        amnezia_wg2_service=amnezia_wg2_service,
        xray_service=xray_service,
    )
