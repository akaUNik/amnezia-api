from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from pathlib import Path

import psutil

from app.core.config import Settings
from app.core.errors import APIError
from app.integrations.commands import CommandExecutionError, CommandRunner, RunOptions
from app.integrations.contracts import AppContract
from app.models.api import (
    Protocol,
    ServerBackupPayload,
    ServerLoadDockerContainerStats,
    ServerLoadDockerStats,
    ServerLoadResponse,
    ServerStatusResponse,
)
from app.services.clients import ClientsService
from app.services.wireguard import AmneziaWG2Service, AmneziaWGService
from app.services.xray import XrayService

logger = logging.getLogger(__name__)


class ServerService:
    def __init__(
        self,
        settings: Settings,
        runner: CommandRunner,
        clients_service: ClientsService,
        xray_service: XrayService,
        amnezia_wg_service: AmneziaWGService,
        amnezia_wg2_service: AmneziaWG2Service,
    ) -> None:
        self.settings = settings
        self.runner = runner
        self.clients_service = clients_service
        self.xray_service = xray_service
        self.amnezia_wg_service = amnezia_wg_service
        self.amnezia_wg2_service = amnezia_wg2_service

    async def get_server_status(self) -> ServerStatusResponse:
        clients = await self.clients_service.get_clients()
        protocols = await self.clients_service.get_enabled_protocols()
        return ServerStatusResponse(
            id=self.settings.SERVER_ID or "",
            region=self.settings.SERVER_REGION or "",
            weight=self.settings.SERVER_WEIGHT or 0,
            maxPeers=self.settings.SERVER_MAX_PEERS or 0,
            totalPeers=sum(len(client.peers) for client in clients),
            protocols=protocols,
        )

    async def export_backup(self) -> ServerBackupPayload:
        protocols = await self.clients_service.get_enabled_protocols()
        if not protocols:
            raise APIError(503, "No protocols available")

        payload = ServerBackupPayload(
            generatedAt=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            serverId=self.settings.SERVER_ID,
            protocols=protocols,
        )
        if Protocol.AMNEZIAWG in protocols:
            payload.amnezia = await self.amnezia_wg_service.export_backup()
        if Protocol.AMNEZIAWG2 in protocols:
            payload.amneziaWg2 = await self.amnezia_wg2_service.export_backup()
        if Protocol.XRAY in protocols:
            payload.xray = await self.xray_service.export_backup()
        return payload

    async def get_server_load(self) -> ServerLoadResponse:
        timestamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        loadavg = tuple(float(value) for value in os.getloadavg())
        memory = psutil.virtual_memory()
        disk = await self._read_disk_stats()
        network = await self._read_network_stats()
        docker = await self._read_docker_stats()
        return ServerLoadResponse(
            timestamp=timestamp,
            uptimeSec=max(0.0, time.time() - psutil.boot_time()),
            loadavg=loadavg,  # type: ignore[arg-type]
            cpu={"cores": max(1, os.cpu_count() or 1)},
            memory={
                "totalBytes": int(memory.total),
                "freeBytes": int(memory.available),
                "usedBytes": int(memory.used),
            },
            disk=disk,
            network=network,
            docker=docker,
        )

    async def import_backup(self, payload: ServerBackupPayload) -> None:
        protocols = payload.protocols or []
        if not protocols:
            raise APIError(400)
        if Protocol.AMNEZIAWG in protocols:
            if not payload.amnezia:
                raise APIError(400)
            await self.amnezia_wg_service.import_backup(payload.amnezia)
        if Protocol.AMNEZIAWG2 in protocols:
            if not payload.amneziaWg2:
                raise APIError(400)
            await self.amnezia_wg2_service.import_backup(payload.amneziaWg2)
        if Protocol.XRAY in protocols:
            if not payload.xray:
                raise APIError(400)
            await self.xray_service.import_backup(payload.xray)

    async def reboot_server(self) -> None:
        try:
            logger.info("Rebooting server")
            await self.runner.run("sudo reboot", RunOptions(timeout_ms=1500))
        except Exception as exc:
            logger.warning("Server reboot failed: %s", exc)

    async def _read_disk_stats(self):
        try:
            result = await self.runner.run("df -kP /", RunOptions(timeout_ms=1500))
        except CommandExecutionError:
            return None
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if len(lines) < 2:
            return None
        columns = re.split(r"\s+", lines[1])
        if len(columns) < 6:
            return None
        total_kb, used_kb, avail_kb = (int(columns[1]), int(columns[2]), int(columns[3]))
        percent_raw = columns[4].strip().replace("%", "")
        return {
            "totalBytes": total_kb * 1024,
            "usedBytes": used_kb * 1024,
            "availableBytes": avail_kb * 1024,
            "usedPercent": float(percent_raw or 0),
        }

    async def _read_network_stats(self):
        path = Path("/proc/net/dev")
        try:
            raw = await asyncio.to_thread(path.read_text, encoding="utf-8")
        except FileNotFoundError:
            return None
        lines = [line.strip() for line in raw.splitlines()[2:] if line.strip()]
        rx_bytes = 0
        tx_bytes = 0
        for line in lines:
            iface_raw, _, rest = line.partition(":")
            iface = iface_raw.strip()
            if iface == "lo" or not rest.strip():
                continue
            parts = re.split(r"\s+", rest.strip())
            rx_bytes += int(parts[0] or 0)
            tx_bytes += int(parts[8] or 0)
        return {"rxBytes": rx_bytes, "txBytes": tx_bytes}

    async def _read_docker_stats(self) -> ServerLoadDockerStats | None:
        containers = [
            AppContract.AmneziaWG.DOCKER_CONTAINER,
            AppContract.AmneziaWG2.DOCKER_CONTAINER,
            AppContract.Xray.DOCKER_CONTAINER,
        ]
        running = await self.clients_service.list_running_docker_containers()
        targets = [name for name in containers if name in running]
        if not targets:
            return None

        stats: list[ServerLoadDockerContainerStats] = []
        for name in targets:
            try:
                stats_command = (
                    "docker stats --no-stream --format "
                    '"{{.Name}}\t{{.CPUPerc}}\t{{.MemUsage}}\t{{.NetIO}}\t{{.PIDs}}" '
                    f"{name}"
                )
                result = await self.runner.run(
                    stats_command,
                    RunOptions(timeout_ms=1500),
                )
            except CommandExecutionError:
                continue
            line = next((line.strip() for line in result.stdout.splitlines() if line.strip()), None)
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) < 5:
                continue
            mem_usage, mem_limit = self._parse_mem_usage(parts[2])
            net_rx, net_tx = self._parse_net_io(parts[3])
            try:
                pids = int(parts[4].strip())
            except ValueError:
                pids = None
            stats.append(
                ServerLoadDockerContainerStats(
                    name=name,
                    cpuPercent=self._parse_cpu_percent(parts[1]),
                    memUsageBytes=mem_usage,
                    memLimitBytes=mem_limit,
                    netRxBytes=net_rx,
                    netTxBytes=net_tx,
                    pids=pids,
                )
            )
        return ServerLoadDockerStats(containers=stats) if stats else None

    @staticmethod
    def _parse_cpu_percent(value: str) -> float | None:
        try:
            return float(value.strip().replace("%", ""))
        except ValueError:
            return None

    @staticmethod
    def _parse_bytes(value: str) -> int | None:
        match = re.match(r"^(\d+(?:\.\d+)?)\s*([A-Za-z]+)?$", value.strip())
        if not match:
            return None
        amount = float(match.group(1))
        units = (match.group(2) or "B").lower()
        factors = {
            "b": 1,
            "bytes": 1,
            "kb": 1000,
            "k": 1000,
            "kib": 1024,
            "mb": 1000**2,
            "mib": 1024**2,
            "gb": 1000**3,
            "gib": 1024**3,
            "tb": 1000**4,
            "tib": 1024**4,
        }
        factor = factors.get(units)
        return int(round(amount * factor)) if factor else None

    @classmethod
    def _parse_mem_usage(cls, value: str) -> tuple[int | None, int | None]:
        left, _, right = value.partition("/")
        return cls._parse_bytes(left), cls._parse_bytes(right)

    @classmethod
    def _parse_net_io(cls, value: str) -> tuple[int | None, int | None]:
        left, _, right = value.partition("/")
        return cls._parse_bytes(left), cls._parse_bytes(right)
