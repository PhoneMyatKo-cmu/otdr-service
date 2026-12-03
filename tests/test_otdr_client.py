import asyncio
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.core.config import Settings
from app.external.otdr_client import (
    OtdrAuthError,
    OtdrClient,
    OtdrDeviceBusyError,
    OtdrMeasurementRequest,
    OtdrNotFoundError,
)


def make_settings(**overrides: object) -> Settings:
    defaults = dict(
        _env_file=None,
        otdr_base_url="https://192.168.60.104/api",
        otdr_username="localadmin",
        otdr_password="secret",
        otdr_serial_number="1706019",
        otdr_token_refresh_buffer_s=60.0,
    )
    defaults.update(overrides)
    return Settings(**defaults)


def make_client(handler, **setting_overrides: object) -> OtdrClient:
    settings = make_settings(**setting_overrides)
    transport = httpx.MockTransport(handler)
    http_client = httpx.AsyncClient(
        base_url=f"{settings.otdr_base_url}/",
        transport=transport,
    )
    return OtdrClient(settings=settings, client=http_client)


@pytest.mark.asyncio
async def test_login_form_encoded_and_start_measurement_payload() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/api/account/login":
            assert request.headers["content-type"].startswith("application/x-www-form-urlencoded")
            form = parse_qs(request.content.decode())
            assert form == {
                "grant_type": ["password"],
                "username": ["localadmin"],
                "password": ["secret"],
            }
            return httpx.Response(
                200,
                json={"access_token": "tok-1", "token_type": "Bearer", "expires_in": 1800},
            )
        if request.url.path == "/api/measurements" and request.method == "POST":
            assert request.headers["authorization"] == "Bearer tok-1"
            body = json.loads(request.content.decode())
            assert body["opticalPath"] == [{"port": "12", "serialNumber": "1706019"}]
            assert body["otdrParameters"]["duration"] == 15.0
            assert body["otdrParameters"]["pulse"] == pytest.approx(3e-9)
            assert body["otdrParameters"]["wavelength"] == pytest.approx(1.65e-6)
            return httpx.Response(200, json="f5766cb6-d7e0-4b83-bfbe-839165eecd4d")
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    client = make_client(handler)
    mid = await client.start_measurement(OtdrMeasurementRequest(port=12))
    assert mid == "f5766cb6-d7e0-4b83-bfbe-839165eecd4d"
    assert len(seen) == 2


@pytest.mark.asyncio
async def test_401_triggers_single_relogin_and_retry() -> None:
    login_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_count
        if request.url.path == "/api/account/login":
            login_count += 1
            return httpx.Response(
                200,
                json={"access_token": f"tok-{login_count}", "token_type": "Bearer", "expires_in": 1800},
            )
        if request.url.path == "/api/measurements/abc":
            if request.headers["authorization"] == "Bearer tok-1":
                return httpx.Response(401, json={"message": "expired"})
            assert request.headers["authorization"] == "Bearer tok-2"
            return httpx.Response(200, json={"id": "abc", "status": "InProgress"})
        raise AssertionError(f"Unexpected request: {request.url}")

    client = make_client(handler)
    data = await client.get_measurement("abc")
    assert data["status"] == "InProgress"
    assert login_count == 2


@pytest.mark.asyncio
async def test_persistent_401_raises_auth_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/account/login":
            return httpx.Response(
                200,
                json={"access_token": "bad-tok", "token_type": "Bearer", "expires_in": 1800},
            )
        return httpx.Response(401)

    client = make_client(handler)
    with pytest.raises(OtdrAuthError):
        await client.get_measurement("abc")


@pytest.mark.asyncio
async def test_concurrent_calls_share_single_login() -> None:
    login_count = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_count
        if request.url.path == "/api/account/login":
            login_count += 1
            await asyncio.sleep(0.02)
            return httpx.Response(
                200,
                json={"access_token": "tok-shared", "token_type": "Bearer", "expires_in": 1800},
            )
        return httpx.Response(200, json=[])

    client = make_client(handler)
    results = await asyncio.gather(
        client.list_measurements(),
        client.list_measurements(),
        client.list_measurements(),
    )
    assert results == [[], [], []]
    assert login_count == 1


@pytest.mark.asyncio
async def test_busy_409_and_not_found_404_and_results_formats() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/account/login":
            return httpx.Response(
                200,
                json={"access_token": "tok", "token_type": "Bearer", "expires_in": 1800},
            )
        if request.url.path == "/api/measurements" and request.method == "POST":
            return httpx.Response(
                409,
                json={"status": 409, "code": 429, "message": "A measurement is already in progress."},
            )
        if request.url.path == "/api/measurements/missing":
            return httpx.Response(404)
        if request.url.path == "/api/results/r1":
            fmt = request.url.params.get("format")
            assert request.url.params.get("api-version") == "1"
            if fmt == "Cidm":
                return httpx.Response(200, json={"id": "r1", "brief": {}})
            if fmt == "Sor":
                return httpx.Response(200, content=b"\x00SOR-BYTES\xff")
        raise AssertionError(f"Unexpected request: {request.method} {request.url}")

    client = make_client(handler)

    with pytest.raises(OtdrDeviceBusyError) as exc_info:
        await client.start_measurement()
    assert exc_info.value.status_code == 409

    with pytest.raises(OtdrNotFoundError):
        await client.get_measurement("missing")

    cidm = await client.get_result_cidm("r1")
    assert cidm == {"id": "r1", "brief": {}}

    sor = await client.get_result_sor("r1")
    assert sor == b"\x00SOR-BYTES\xff"
