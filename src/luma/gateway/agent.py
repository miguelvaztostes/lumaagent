"""Gateway agent: runs on the client's host and answers only approved checks for itself.

Order of checks (all fail closed): size and signature -> schema -> gateway id -> target ->
expiry and clock skew -> nonce (replay) -> rate limit -> check registered -> version ->
closed parameters -> bounded execution -> output limits -> signed response.
"""

import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from luma.gateway.checks import DEFAULT_CHECKS, CheckSpec, HostReader
from luma.gateway.protocol import (
    MAX_TTL_SECONDS,
    CheckRequest,
    CheckResponse,
    CheckStatus,
    DenyCode,
    open_sealed,
    seal,
    ttl_ok,
)

NIL = UUID(int=0)
MAX_OUTPUT_CHARS = 8_192


def _utc_now() -> datetime:
    return datetime.now(UTC)


class GatewayAgent:
    def __init__(
        self,
        *,
        gateway_id: str,
        target: str,
        key: bytes,
        host_root: Path = Path("/"),
        checks: dict[str, CheckSpec] | None = None,
        clock: Callable[[], datetime] = _utc_now,
        skew_seconds: int = 30,
        max_requests_per_minute: int = 30,
    ) -> None:
        if len(key) < 32:
            raise ValueError("gateway key must have at least 32 bytes")
        self._gateway_id = gateway_id
        self._target = target
        self._key = key
        self._host = HostReader(host_root)
        self._checks = dict(DEFAULT_CHECKS if checks is None else checks)
        self._clock = clock
        self._skew = skew_seconds
        self._rate = max_requests_per_minute
        self._nonces: dict[str, datetime] = {}
        self._recent: deque[float] = deque()
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="luma-check")

    def handle(self, raw: bytes) -> bytes:
        started = time.monotonic()
        payload = open_sealed(raw, self._key)
        if payload is None:
            return self._deny(None, DenyCode.BAD_SIGNATURE)
        try:
            request = CheckRequest.model_validate(payload, strict=False)
        except ValidationError:
            return self._deny(None, DenyCode.MALFORMED)
        if request.gateway_id != self._gateway_id:
            return self._deny(request, DenyCode.WRONG_GATEWAY)
        if request.target != self._target:
            return self._deny(request, DenyCode.WRONG_TARGET)
        now = self._clock()
        if not ttl_ok(request.issued_at, request.expires_at, now, self._skew):
            return self._deny(request, DenyCode.EXPIRED)
        if not self._remember(request.nonce, now):
            return self._deny(request, DenyCode.REPLAY)
        if not self._admit():
            return self._deny(request, DenyCode.RATE_LIMITED)
        spec = self._checks.get(request.check)
        if spec is None:
            return self._deny(request, DenyCode.UNKNOWN_CHECK)
        if spec.version != request.check_version:
            return self._deny(request, DenyCode.VERSION_MISMATCH)
        try:
            params = spec.params.model_validate(request.params)
        except ValidationError:
            return self._deny(request, DenyCode.INVALID_PARAMS)

        future = self._executor.submit(spec.run, self._host, params)
        try:
            output = future.result(timeout=spec.timeout_seconds)
        except FutureTimeout:
            future.cancel()
            return self._respond(request, CheckStatus.TIMEOUT, started)
        except Exception:
            # Generic on purpose: no file contents or paths in error responses.
            return self._respond(request, CheckStatus.ERROR, started)
        bounded, truncated = _bound(output)
        return self._respond(request, CheckStatus.OK, started, bounded, truncated)

    # ------------------------------------------------------------------ internals

    def _remember(self, nonce: str, now: datetime) -> bool:
        horizon = timedelta(seconds=MAX_TTL_SECONDS + 2 * self._skew)
        with self._lock:
            for seen, at in list(self._nonces.items()):
                if now - at > horizon:
                    del self._nonces[seen]
            if nonce in self._nonces:
                return False
            self._nonces[nonce] = now
            return True

    def _admit(self) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._recent and now - self._recent[0] > 60:
                self._recent.popleft()
            if len(self._recent) >= self._rate:
                return False
            self._recent.append(now)
            return True

    def _deny(self, request: CheckRequest | None, code: DenyCode) -> bytes:
        return seal(
            CheckResponse(
                request_id=request.request_id if request else NIL,
                # Denials echo the request so the caller can match them; they carry no data.
                gateway_id=request.gateway_id if request else self._gateway_id,
                target=request.target if request else self._target,
                check=request.check if request else "unknown",
                status=CheckStatus.DENIED,
                deny_code=code,
                completed_at=self._clock(),
            ),
            self._key,
        )

    def _respond(
        self,
        request: CheckRequest,
        status: CheckStatus,
        started: float,
        output: dict[str, Any] | None = None,
        truncated: bool = False,
    ) -> bytes:
        return seal(
            CheckResponse(
                request_id=request.request_id,
                gateway_id=self._gateway_id,
                target=self._target,
                check=request.check,
                status=status,
                output=output or {},
                truncated=truncated,
                duration_ms=int((time.monotonic() - started) * 1000),
                completed_at=self._clock(),
            ),
            self._key,
        )


def _bound(output: dict[str, Any]) -> tuple[dict[str, Any], bool]:
    from luma.gateway.protocol import canonical

    if len(canonical(output)) <= MAX_OUTPUT_CHARS:
        return output, False
    trimmed = dict(output)
    for key, value in output.items():
        if isinstance(value, list):
            items = list(value)
            while items and len(canonical(trimmed | {key: items})) > MAX_OUTPUT_CHARS:
                items.pop()
            trimmed[key] = items
    if len(canonical(trimmed)) > MAX_OUTPUT_CHARS:
        return {}, True
    return trimmed, True
