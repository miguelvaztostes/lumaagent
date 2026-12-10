"""Minimal read-only Prometheus HTTP API client.

Only ``GET`` on three fixed endpoints. Queries are produced by the connector from server-side
templates; this client never accepts a path or URL from callers.
"""

import json
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from luma.connectors.egress import check_destination

ENDPOINTS = {
    "query": "/api/v1/query",
    "query_range": "/api/v1/query_range",
    "buildinfo": "/api/v1/status/buildinfo",
}
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


class PrometheusError(Exception):
    """Sanitized failure; never carries server text, URL or token."""


class PrometheusClient:
    def __init__(
        self,
        url: str,
        token: SecretStr | None = None,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        allow_insecure_http: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        parts = urlsplit(url)
        if parts.scheme not in {"https", "http"} or not parts.hostname:
            raise ValueError("prometheus url must be an absolute http(s) url")
        check_destination(parts.hostname, label="prometheus", allow_loopback=allow_insecure_http)
        if parts.scheme == "http" and not allow_insecure_http:
            raise ValueError("prometheus url must use https outside the lab")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("prometheus url must not carry credentials, query or fragment")
        self._base = url.rstrip("/")
        self._token = token
        self._http = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            verify=True,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def get(self, endpoint: str, params: dict[str, str] | None = None) -> Any:
        path = ENDPOINTS.get(endpoint)
        if path is None:
            raise PrometheusError("endpoint is not allowlisted")
        headers = {"Accept": "application/json"}
        if self._token is not None:
            headers["Authorization"] = f"Bearer {self._token.get_secret_value()}"
        try:
            with self._http.stream(
                "GET", self._base + path, params=params or {}, headers=headers
            ) as response:
                if response.status_code != 200:
                    raise PrometheusError("prometheus returned an unexpected http status")
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise PrometheusError("prometheus response exceeds the size limit")
        except httpx.TimeoutException as error:
            raise PrometheusError("prometheus request timed out") from error
        except httpx.HTTPError as error:
            raise PrometheusError("prometheus request failed") from error
        try:
            body = json.loads(content)
        except ValueError as error:
            raise PrometheusError("prometheus returned invalid json") from error
        if not isinstance(body, dict) or body.get("status") != "success" or "data" not in body:
            raise PrometheusError("prometheus rejected the request")
        return body["data"]
