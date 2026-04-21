from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import APIRouter, Depends, FastAPI, Header, Request

from app.core.errors import APIError
from app.core.messages import DELETED, REBOOTING, SAVED
from app.models.api import (
    ActionResponse,
    ClientsQuery,
    ClientsResponse,
    CreateClientRequest,
    CreateClientResponse,
    DeleteClientRequest,
    ServerBackupPayload,
    ServerLoadResponse,
    ServerStatusResponse,
    UpdateClientRequest,
)
from app.services.container import AppServices


def get_services(request: Request) -> AppServices:
    return request.app.state.services


async def require_api_key(
    services: AppServices = Depends(get_services),
    api_key: str | None = Header(default=None, alias="x-api-key"),
) -> None:
    if api_key != services.settings.FASTIFY_API_KEY:
        raise APIError(401)


def build_api_router() -> APIRouter:
    router = APIRouter()

    @router.get("/healthz", summary="Healthcheck")
    async def healthz() -> dict[str, bool]:
        return {"ok": True}

    @router.get(
        "/clients",
        response_model=ClientsResponse,
        tags=["Clients"],
        summary="Get all clients",
        dependencies=[Depends(require_api_key)],
    )
    async def get_clients(
        _: ClientsQuery = Depends(),
        services: AppServices = Depends(get_services),
    ) -> ClientsResponse:
        clients = await services.clients_service.get_clients()
        return ClientsResponse(total=len(clients), items=clients)

    @router.post(
        "/clients",
        response_model=CreateClientResponse,
        tags=["Clients"],
        summary="Create a new client",
        dependencies=[Depends(require_api_key)],
    )
    async def create_client(
        body: CreateClientRequest,
        services: AppServices = Depends(get_services),
    ) -> CreateClientResponse:
        client = await services.clients_service.create_client(
            client_name=body.clientName,
            protocol=body.protocol,
            expires_at=body.expiresAt,
        )
        return CreateClientResponse(message=SAVED, client=client)

    @router.patch(
        "/clients",
        response_model=ActionResponse,
        tags=["Clients"],
        summary="Update a client",
        dependencies=[Depends(require_api_key)],
    )
    async def update_client(
        body: UpdateClientRequest,
        services: AppServices = Depends(get_services),
    ) -> ActionResponse:
        expires_at = body.expiresAt if "expiresAt" in body.model_fields_set else ...
        await services.clients_service.update_client(
            client_id=body.clientId,
            protocol=body.protocol,
            expires_at=expires_at,
            status=body.status,
        )
        return ActionResponse(message=SAVED)

    @router.delete(
        "/clients",
        response_model=ActionResponse,
        tags=["Clients"],
        summary="Delete a client",
        dependencies=[Depends(require_api_key)],
    )
    async def delete_client(
        body: DeleteClientRequest,
        services: AppServices = Depends(get_services),
    ) -> ActionResponse:
        await services.clients_service.delete_client(
            client_id=body.clientId,
            protocol=body.protocol,
        )
        return ActionResponse(message=DELETED)

    @router.get(
        "/server",
        response_model=ServerStatusResponse,
        tags=["Server"],
        summary="Get current server status",
        dependencies=[Depends(require_api_key)],
    )
    async def get_server(
        services: AppServices = Depends(get_services),
    ) -> ServerStatusResponse:
        return await services.server_service.get_server_status()

    @router.get(
        "/server/load",
        response_model=ServerLoadResponse,
        tags=["Server"],
        summary="Get server load metrics",
        dependencies=[Depends(require_api_key)],
    )
    async def get_server_load(
        services: AppServices = Depends(get_services),
    ) -> ServerLoadResponse:
        return await services.server_service.get_server_load()

    @router.get(
        "/server/backup",
        response_model=ServerBackupPayload,
        tags=["Server"],
        summary="Export server backup",
        dependencies=[Depends(require_api_key)],
    )
    async def get_server_backup(
        services: AppServices = Depends(get_services),
    ) -> ServerBackupPayload:
        return await services.server_service.export_backup()

    @router.post(
        "/server/backup",
        response_model=ServerStatusResponse,
        tags=["Server"],
        summary="Import server backup",
        dependencies=[Depends(require_api_key)],
    )
    async def import_server_backup(
        body: ServerBackupPayload,
        services: AppServices = Depends(get_services),
    ) -> ServerStatusResponse:
        await services.server_service.import_backup(body)
        return await services.server_service.get_server_status()

    @router.post(
        "/server/reboot",
        response_model=ActionResponse,
        tags=["Server"],
        summary="Reboot the server",
        dependencies=[Depends(require_api_key)],
    )
    async def reboot_server(
        services: AppServices = Depends(get_services),
    ) -> ActionResponse:
        await services.server_service.reboot_server()
        return ActionResponse(message=REBOOTING)

    return router


@asynccontextmanager
async def scheduler_lifespan(app: FastAPI) -> AsyncIterator[None]:
    services: AppServices = app.state.services
    scheduler = AsyncIOScheduler()
    services.scheduler = scheduler
    cleanup_lock = app.state.cleanup_lock

    async def cleanup_expired_clients_job() -> None:
        async with cleanup_lock:
            await services.clients_service.cleanup_expired_clients()

    scheduler.add_job(
        cleanup_expired_clients_job,
        trigger="interval",
        hours=1,
        id="cleanup-expired-clients",
        max_instances=1,
        replace_existing=True,
    )
    scheduler.start()
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)
