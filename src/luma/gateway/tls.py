"""mTLS for the gateway: TLS 1.3 only; both sides present certificates from a private CA."""

import socket
import ssl
import threading
from pathlib import Path

from luma.gateway.agent import GatewayAgent
from luma.gateway.client import GatewayProtocolError, read_frame, write_frame


def client_context(ca_file: Path, cert_file: Path, key_file: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED
    context.check_hostname = True
    context.load_verify_locations(cafile=str(ca_file))
    context.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    return context


def server_context(ca_file: Path, cert_file: Path, key_file: Path) -> ssl.SSLContext:
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    context.verify_mode = ssl.CERT_REQUIRED  # client certificate is mandatory
    context.load_verify_locations(cafile=str(ca_file))
    context.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
    return context


class GatewayServer:
    """Minimal threaded mTLS listener in front of a ``GatewayAgent`` (fixture and lab use)."""

    def __init__(
        self,
        agent: GatewayAgent,
        context: ssl.SSLContext,
        *,
        host: str = "127.0.0.1",
        port: int = 0,
        timeout_seconds: float = 10.0,
    ) -> None:
        if context.verify_mode is not ssl.CERT_REQUIRED:
            raise ValueError("gateway server must require client certificates")
        self._agent = agent
        self._context = context
        self._timeout = timeout_seconds
        self._sock = socket.create_server((host, port))
        self._sock.settimeout(0.2)
        self.address = self._sock.getsockname()[:2]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "GatewayServer":
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=2)
        self._sock.close()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                raw, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            raw.settimeout(self._timeout)
            try:
                with self._context.wrap_socket(raw, server_side=True) as conn:
                    write_frame(conn, self._agent.handle(read_frame(conn)))
            except (OSError, ssl.SSLError, GatewayProtocolError):
                continue
