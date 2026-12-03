import asyncio
from dataclasses import dataclass
import logging
import time
from typing import Any

import httpx

from app.core.config import Settings

logger = logging.getLogger(__name__)

RESULT_FORMAT_CIDM = "Cidm"
RESULT_FORMAT_SOR = "Sor"


class OtdrClientError(Exception):
    """Base error for EXFO OTDR device API failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        body: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class OtdrAuthError(OtdrClientError):
    """Authentication with the EXFO OTDR device failed."""


class OtdrDeviceBusyError(OtdrClientError):
    """EXFO OTDR device rejected the request because a measurement is in progress."""


class OtdrNotFoundError(OtdrClientError):
    """Requested measurement or result was not found on the EXFO OTDR device."""


@dataclass(slots=True)
class OtdrMeasurementRequest:
    """Human-friendly OTDR measurement parameters."""

    port: int = 1
    serial_number: str | None = None
    auto_settings: bool = False
    duration_s: float = 15.0
    pulse_ns: float = 3.0
    wavelength_nm: float = 1650.0
    splice_loss_threshold: float = 0.02
    reflectance_threshold: float = -75.0
    end_of_fiber_threshold: float = 4.0

    def to_device_payload(self, default_serial_number: str) -> dict[str, Any]:
        serial = self.serial_number if self.serial_number is not None else default_serial_number
        return {
            "acquisition": "AdHoc",
            "type": "Otdr",
            "opticalPath": [
                {"port": str(self.port), "serialNumber": serial},
            ],
            "otdrParameters": {
                "autoSettings": self.auto_settings,
                "duration": self.duration_s,
                "pulse": self.pulse_ns / 1e9,
                "wavelength": self.wavelength_nm / 1e9,
                "spliceLossThreshold": self.splice_loss_threshold,
                "reflectanceThreshold": self.reflectance_threshold,
                "endOfFiberThreshold": self.end_of_fiber_threshold,
            },
        }


def _safe_body(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return response.text


class OtdrClient:
    """Async client for the EXFO OTDR REST API with automatic token renewal."""

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._owns_client = client is None
        # TODO: replace verify=False with SSLContext built from settings.otdr_ca_cert_path
        self._client = client or httpx.AsyncClient(
            base_url=f"{settings.otdr_base_url.rstrip('/')}/",
            timeout=settings.otdr_http_timeout_s,
            verify=False,
        )

        self._access_token: str | None = None
        self._token_expires_at: float = 0.0
        self._token_lock = asyncio.Lock()

    async def __aenter__(self) -> "OtdrClient":
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    def _is_token_valid(self) -> bool:
        return self._access_token is not None and time.monotonic() < self._token_expires_at

    async def _authenticate(self) -> str:
        try:
            response = await self._client.post(
                "account/login",
                data={
                    "grant_type": "password",
                    "username": self._settings.otdr_username,
                    "password": self._settings.otdr_password.get_secret_value(),
                },
            )
        except httpx.HTTPError as exc:
            raise OtdrAuthError(f"Login request failed: {exc}") from exc

        if response.status_code != 200:
            raise OtdrAuthError(
                f"Login rejected with HTTP {response.status_code}",
                status_code=response.status_code,
                body=_safe_body(response),
            )

        payload = _safe_body(response)
        if not isinstance(payload, dict) or not payload.get("access_token"):
            raise OtdrAuthError(
                "Login response missing access_token",
                status_code=response.status_code,
                body=payload,
            )

        token = str(payload["access_token"])
        expires_in = float(payload.get("expires_in", 1800))
        ttl = max(0.0, expires_in - self._settings.otdr_token_refresh_buffer_s)

        self._access_token = token
        self._token_expires_at = time.monotonic() + ttl
        logger.debug("Authenticated with EXFO OTDR device (expires_in=%.0fs)", expires_in)
        return token

    async def _get_token(
        self,
        *,
        force_refresh: bool = False,
        failed_token: str | None = None,
    ) -> str:
        if not force_refresh and self._is_token_valid():
            assert self._access_token is not None
            return self._access_token

        async with self._token_lock:
            if not force_refresh and self._is_token_valid():
                assert self._access_token is not None
                return self._access_token
            # If another coroutine already refreshed the token after a 401, reuse it.
            if (
                force_refresh
                and failed_token is not None
                and self._access_token is not None
                and self._access_token != failed_token
                and self._is_token_valid()
            ):
                return self._access_token
            return await self._authenticate()

    async def login(self) -> str:
        """Explicitly authenticate and cache a fresh Bearer token."""
        return await self._get_token(force_refresh=True)

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        token = await self._get_token()
        response = await self._send_with_token(method, path, token, **kwargs)

        if response.status_code == 401:
            logger.warning("EXFO OTDR returned 401 for %s %s; re-authenticating once", method, path)
            token = await self._get_token(force_refresh=True, failed_token=token)
            response = await self._send_with_token(method, path, token, **kwargs)
            if response.status_code == 401:
                raise OtdrAuthError(
                    f"Unauthorized after token refresh for {method} {path}",
                    status_code=401,
                    body=_safe_body(response),
                )

        return response

    async def _send_with_token(
        self,
        method: str,
        path: str,
        token: str,
        **kwargs: Any,
    ) -> httpx.Response:
        headers = dict(kwargs.pop("headers", {}) or {})
        headers["Authorization"] = f"Bearer {token}"
        try:
            return await self._client.request(method, path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise OtdrClientError(f"OTDR request {method} {path} failed: {exc}") from exc

    async def start_measurement(self, request: OtdrMeasurementRequest | None = None) -> str:
        """Start an ad-hoc OTDR measurement and return the device measurement UUID."""
        req = request or OtdrMeasurementRequest(port=self._settings.otdr_default_port)
        payload = req.to_device_payload(self._settings.otdr_serial_number)
        response = await self._request("POST", "measurements", json=payload)

        if response.status_code == 409:
            raise OtdrDeviceBusyError(
                "A measurement is already in progress on the OTDR device",
                status_code=409,
                body=_safe_body(response),
            )
        if not response.is_success:
            raise OtdrClientError(
                f"Failed to start measurement (HTTP {response.status_code})",
                status_code=response.status_code,
                body=_safe_body(response),
            )

        body = _safe_body(response)
        if not isinstance(body, str) or not body.strip():
            raise OtdrClientError(
                "Unexpected measurement ID response from OTDR device",
                status_code=response.status_code,
                body=body,
            )
        return body

    async def list_measurements(self) -> list[dict[str, Any]]:
        """Return the device's recent measurements list."""
        response = await self._request("GET", "measurements")
        if not response.is_success:
            raise OtdrClientError(
                f"Failed to list measurements (HTTP {response.status_code})",
                status_code=response.status_code,
                body=_safe_body(response),
            )
        body = _safe_body(response)
        if not isinstance(body, list):
            raise OtdrClientError(
                "Unexpected measurements list payload",
                status_code=response.status_code,
                body=body,
            )
        return body

    async def get_measurement(self, device_measurement_id: str) -> dict[str, Any]:
        """Fetch status and metadata for a measurement by device UUID."""
        response = await self._request("GET", f"measurements/{device_measurement_id}")
        if response.status_code == 404:
            raise OtdrNotFoundError(
                f"Measurement {device_measurement_id} not found on device",
                status_code=404,
                body=_safe_body(response),
            )
        if not response.is_success:
            raise OtdrClientError(
                f"Failed to get measurement {device_measurement_id} (HTTP {response.status_code})",
                status_code=response.status_code,
                body=_safe_body(response),
            )
        body = _safe_body(response)
        if not isinstance(body, dict):
            raise OtdrClientError(
                "Unexpected measurement payload",
                status_code=response.status_code,
                body=body,
            )
        return body

    async def get_result_cidm(
        self,
        result_id: str,
        *,
        api_version: str = "1",
    ) -> dict[str, Any]:
        """Fetch full CIDM JSON result for a completed measurement."""
        response = await self._request(
            "GET",
            f"results/{result_id}",
            params={"format": RESULT_FORMAT_CIDM, "api-version": api_version},
        )
        if response.status_code == 404:
            raise OtdrNotFoundError(
                f"CIDM result {result_id} not found on device",
                status_code=404,
                body=_safe_body(response),
            )
        if not response.is_success:
            raise OtdrClientError(
                f"Failed to fetch CIDM result {result_id} (HTTP {response.status_code})",
                status_code=response.status_code,
                body=_safe_body(response),
            )
        body = _safe_body(response)
        if not isinstance(body, dict):
            raise OtdrClientError(
                "Unexpected CIDM result payload",
                status_code=response.status_code,
                body=body,
            )
        return body

    async def get_result_sor(
        self,
        result_id: str,
        *,
        api_version: str = "1",
    ) -> bytes:
        """Fetch raw binary SOR file for a completed measurement."""
        response = await self._request(
            "GET",
            f"results/{result_id}",
            params={"format": RESULT_FORMAT_SOR, "api-version": api_version},
        )
        if response.status_code == 404:
            raise OtdrNotFoundError(
                f"SOR result {result_id} not found on device",
                status_code=404,
                body=_safe_body(response),
            )
        if not response.is_success:
            raise OtdrClientError(
                f"Failed to fetch SOR result {result_id} (HTTP {response.status_code})",
                status_code=response.status_code,
                body=_safe_body(response),
            )
        return response.content
