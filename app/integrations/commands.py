from __future__ import annotations

import asyncio
import json
import shlex
from dataclasses import dataclass

from app.core.errors import APIError
from app.core.messages import CONTAINER_NOT_AVAILABLE, DOCKER_NOT_AVAILABLE
from app.models.api import ClientTableEntry, CommandResult


@dataclass
class RunOptions:
    timeout_ms: int = 5000
    max_output_bytes: int = 10 * 1024 * 1024


class CommandExecutionError(RuntimeError):
    def __init__(self, command: str, stdout: str, stderr: str) -> None:
        self.command = command
        self.stdout = stdout
        self.stderr = stderr
        super().__init__(f"Command failed: {command}\n{stderr or stdout}".strip())


def is_docker_daemon_unavailable(message: str) -> bool:
    lowered = message.lower()
    return (
        "cannot connect to the docker daemon" in lowered
        or "docker: not found" in lowered
        or "command not found: docker" in lowered
    )


def is_docker_container_unavailable(message: str) -> bool:
    lowered = message.lower()
    return (
        "no such container" in lowered
        or "is not running" in lowered
        or "docker: error response from daemon" in lowered
    )


class CommandRunner:
    async def run(self, command: str, options: RunOptions | None = None) -> CommandResult:
        options = options or RunOptions()
        process = await asyncio.create_subprocess_shell(
            command,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout_bytes, stderr_bytes = await asyncio.wait_for(
                process.communicate(),
                timeout=options.timeout_ms / 1000,
            )
        except asyncio.TimeoutError as exc:
            process.kill()
            await process.wait()
            raise CommandExecutionError(command, "", "Command timed out") from exc

        stdout = stdout_bytes.decode("utf-8", errors="ignore")
        stderr = stderr_bytes.decode("utf-8", errors="ignore")
        if process.returncode != 0:
            raise CommandExecutionError(command, stdout, stderr)
        return CommandResult(stdout=stdout, stderr=stderr)


class DockerContainerConnection:
    def __init__(self, runner: CommandRunner, container_name: str) -> None:
        self.runner = runner
        self.container_name = container_name

    def build_command(self, command: str) -> str:
        return f"docker exec {self.container_name} sh -lc {shlex.quote(command)}"

    async def run(self, command: str, options: RunOptions | None = None) -> CommandResult:
        final_command = self.build_command(command)
        try:
            return await self.runner.run(final_command, options)
        except CommandExecutionError as exc:
            message = str(exc)
            if is_docker_daemon_unavailable(message):
                raise APIError(503, DOCKER_NOT_AVAILABLE) from exc
            if is_docker_container_unavailable(message):
                raise APIError(503, CONTAINER_NOT_AVAILABLE) from exc
            raise

    async def read_file(self, path: str) -> str:
        result = await self.run(f"cat {path} 2>/dev/null || true")
        return result.stdout

    async def write_file(self, path: str, content: str) -> None:
        heredoc = f"cat > {path} <<'__CODEX_EOF__'\n{content}\n__CODEX_EOF__"
        await self.run(heredoc)

    async def read_clients_table(self, path: str) -> list[ClientTableEntry]:
        raw = await self.read_file(path)
        try:
            parsed = json.loads(raw or "[]")
        except json.JSONDecodeError:
            return []
        if isinstance(parsed, list):
            return [ClientTableEntry.model_validate(item) for item in parsed]
        if isinstance(parsed, dict):
            return [
                ClientTableEntry(
                    clientId=client_id,
                    userData=value if isinstance(value, dict) else None,
                )
                for client_id, value in parsed.items()
            ]
        return []

    async def write_clients_table(self, path: str, table: list[ClientTableEntry]) -> None:
        payload = json.dumps(
            [entry.model_dump(exclude_none=True) for entry in table],
            ensure_ascii=False,
        )
        await self.write_file(path, payload)
