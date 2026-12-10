"""Minimal read-only Loki HTTP API client.

``GET`` only, on a fixed allowlist of endpoints. The base URL may point at Loki directly or at a
Grafana datasource proxy (``/api/datasources/proxy/uid/<uid>``). Multi-tenant Loki is supported
with a fixed ``X-Scope-OrgID`` configured per Luma tenant, never chosen by a request.
"""

import json
import re
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from luma.connectors.egress import check_destination

ENDPOINTS = {
    "query_range": "/loki/api/v1/query_range",
    "series": "/loki/api/v1/series",
    "buildinfo": "/loki/api/v1/status/buildinfo",
}
UNWRAPPED = frozenset({"buildinfo"})
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 8 * 1024 * 1024
SAFE_ORG_ID = re.compile(r"^[A-Za-z0-9_.\-]{1,128}$")


class LokiError(Exception):
    """Sanitized failure; never carries server text, URL or token."""


class LokiClient:
    def __init__(
        self,
        url: str,
        token: SecretStr | None = None,
        *,
        org_id: str | None = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        allow_insecure_http: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        parts = urlsplit(url)
        if parts.scheme not in {"https", "http"} or not parts.hostname:
            raise ValueError("loki url must be an absolute http(s) url")
        check_destination(parts.hostname, label="loki", allow_loopback=allow_insecure_http)
        if parts.scheme == "http" and not allow_insecure_http:
            raise ValueError("loki url must use https outside the lab")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("loki url must not carry credentials, query or fragment")
        if org_id is not None and not SAFE_ORG_ID.fullmatch(org_id):
            raise ValueError("invalid loki org id")
        self._base = url.rstrip("/")
        self._token = token
        self._org_id = org_id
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
            raise LokiError("endpoint is not allowlisted")
        headers = {"Accept": "application/json"}
        if self._token is not None:
            headers["Authorization"] = f"Bearer {self._token.get_secret_value()}"
        if self._org_id is not None:
            headers["X-Scope-OrgID"] = self._org_id
        try:
            with self._http.stream(
                "GET", self._base + path, params=params or {}, headers=headers
            ) as response:
                if response.status_code != 200:
                    raise LokiError("loki returned an unexpected http status")
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise LokiError("loki response exceeds the size limit")
        except httpx.TimeoutException as error:
            raise LokiError("loki request timed out") from error
        except httpx.HTTPError as error:
            raise LokiError("loki request failed") from error
        try:
            body = json.loads(content)
        except ValueError as error:
            raise LokiError("loki returned invalid json") from error
        if endpoint in UNWRAPPED:
            if not isinstance(body, dict):
                raise LokiError("loki returned an invalid document")
            return body
        if not isinstance(body, dict) or body.get("status") != "success" or "data" not in body:
            raise LokiError("loki rejected the request")
        return body["data"]
