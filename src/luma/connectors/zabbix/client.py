"""Minimal read-only Zabbix JSON-RPC client.

- Only allowlisted ``*.get`` methods (plus ``apiinfo.version``) can be called.
- Authentication uses ``Authorization: Bearer`` with a restricted API token; the deprecated
  ``auth`` body field is never sent (removed in recent Zabbix versions).
- Fixed base URL from server configuration, HTTPS by default, TLS verification on, no redirects,
  bounded timeout and response size. Error text from Zabbix is not propagated.
"""

import json
from collections.abc import Mapping
from itertools import count
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import SecretStr

from luma.connectors.egress import check_destination

ALLOWED_METHODS = frozenset(
    {
        "apiinfo.version",
        "host.get",
        "problem.get",
        "item.get",
        "history.get",
        "trend.get",
        "template.get",
        "trigger.get",
    }
)
UNAUTHENTICATED_METHODS = frozenset({"apiinfo.version"})
DEFAULT_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024


class ZabbixError(Exception):
    """Sanitized failure; never carries the server's message, URL or token."""


class ZabbixClient:
    def __init__(
        self,
        url: str,
        token: SecretStr,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        allow_insecure_http: bool = False,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        parts = urlsplit(url)
        if parts.scheme not in {"https", "http"} or not parts.hostname:
            raise ValueError("zabbix url must be an absolute http(s) url")
        check_destination(parts.hostname, label="zabbix", allow_loopback=allow_insecure_http)
        if parts.scheme == "http" and not allow_insecure_http:
            raise ValueError("zabbix url must use https outside the lab")
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("zabbix url must not carry credentials, query or fragment")
        if not parts.path.endswith("api_jsonrpc.php"):
            raise ValueError("zabbix url must point to api_jsonrpc.php")
        self._url = url
        self._token = token
        self._ids = count(1)
        self._http = httpx.Client(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            verify=True,
            transport=transport,
        )

    def close(self) -> None:
        self._http.close()

    def call(self, method: str, params: Mapping[str, Any]) -> Any:
        if method not in ALLOWED_METHODS:
            raise ZabbixError("method is not allowlisted")
        headers = {"Content-Type": "application/json-rpc"}
        if method not in UNAUTHENTICATED_METHODS:
            headers["Authorization"] = f"Bearer {self._token.get_secret_value()}"
        payload = {
            "jsonrpc": "2.0",
            "method": method,
            "params": dict(params),
            "id": next(self._ids),
        }
        content = self._post(payload, headers)
        try:
            body = json.loads(content)
        except ValueError as error:
            raise ZabbixError("zabbix returned invalid json") from error
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
            raise ZabbixError("zabbix returned an invalid json-rpc envelope")
        if "error" in body:
            raise ZabbixError("zabbix rejected the request")
        if "result" not in body:
            raise ZabbixError("zabbix response has no result")
        return body["result"]

    def _post(self, payload: dict[str, Any], headers: dict[str, str]) -> bytes:
        try:
            with self._http.stream("POST", self._url, json=payload, headers=headers) as response:
                if response.status_code != 200:
                    raise ZabbixError("zabbix returned an unexpected http status")
                content = bytearray()
                for chunk in response.iter_bytes():
                    content.extend(chunk)
                    if len(content) > MAX_RESPONSE_BYTES:
                        raise ZabbixError("zabbix response exceeds the size limit")
                return bytes(content)
        except httpx.TimeoutException as error:
            raise ZabbixError("zabbix request timed out") from error
        except httpx.HTTPError as error:
            raise ZabbixError("zabbix request failed") from error
