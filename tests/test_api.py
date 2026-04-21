from __future__ import annotations

from fastapi.testclient import TestClient

from app.models.api import ClientPeer, ClientRecord, PeerStatus, Protocol, TrafficStats


def test_healthz_is_public(client: TestClient) -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"ok": True}


def test_clients_route_requires_api_key(client: TestClient) -> None:
    response = client.get("/clients")
    assert response.status_code == 401
    assert response.json() == {"message": "Unauthorized"}


def test_get_clients_returns_expected_envelope(client: TestClient, app_services) -> None:
    app_services.clients_service.clients = [
        ClientRecord(
            username="alice",
            peers=[
                ClientPeer(
                    id="peer-1",
                    name="iPhone",
                    allowedIps=["10.8.1.5/32"],
                    lastHandshake=123,
                    traffic=TrafficStats(received=10, sent=20),
                    endpoint="1.2.3.4:51820",
                    online=True,
                    expiresAt=None,
                    status=PeerStatus.ACTIVE,
                    protocol=Protocol.AMNEZIAWG,
                )
            ],
        )
    ]
    response = client.get("/clients", headers={"x-api-key": "test-key"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["total"] == 1
    assert payload["items"][0]["username"] == "alice"


def test_create_client_uses_schema_default_protocol(client: TestClient, app_services) -> None:
    response = client.post(
        "/clients",
        headers={"x-api-key": "test-key"},
        json={"clientName": "alice"},
    )
    assert response.status_code == 200
    assert response.json()["client"]["protocol"] == "amneziawg2"
    assert app_services.clients_service.created_with["protocol"] == Protocol.AMNEZIAWG2


def test_update_client_validation_maps_to_400(client: TestClient) -> None:
    response = client.patch(
        "/clients",
        headers={"x-api-key": "test-key"},
        json={"expiresAt": 123},
    )
    assert response.status_code == 400
    payload = response.json()
    assert payload["message"] == "Validation error"
    assert payload["errors"]


def test_update_client_preserves_omitted_expires_at(client: TestClient, app_services) -> None:
    response = client.patch(
        "/clients",
        headers={"x-api-key": "test-key"},
        json={"clientId": "peer-1", "status": "disabled"},
    )
    assert response.status_code == 200
    assert app_services.clients_service.updated_with["expires_at"] is ...


def test_docs_metrics_and_scheduler_are_available(
    client: TestClient,
    app_services,
) -> None:
    docs = client.get("/docs")
    metrics = client.get("/metrics")
    assert docs.status_code == 200
    assert metrics.status_code == 200
    assert "amnezia_api_http_requests_total" in metrics.text
    assert app_services.scheduler is not None
    assert app_services.scheduler.get_job("cleanup-expired-clients") is not None
