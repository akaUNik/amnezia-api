from __future__ import annotations

from http import HTTPStatus

SAVED = "Saved"
DELETED = "Deleted"
REBOOTING = "Server reboot requested"
VALIDATION_ERROR = "Validation error"
FILE_TOO_LARGE = "Request body is too large"
INVALID_MEDIA_TYPE = "Invalid media type"
UNKNOWN_ERROR = "Unknown error"
DOCKER_NOT_AVAILABLE = "Docker daemon is unavailable"
CONTAINER_NOT_AVAILABLE = "Required container is unavailable"
NO_PROTOCOLS_AVAILABLE = "No protocols available"
SERVER_PUBLIC_HOST_REQUIRED = "SERVER_PUBLIC_HOST must point to the public server host"


def default_status_message(status_code: int) -> str:
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return UNKNOWN_ERROR
