"""SSH probe connector against an in-process SSH server that runs the real luma-probe (T36).

The fake server mirrors the production setup: public-key auth only, and every exec request is
ignored except as SSH_ORIGINAL_COMMAND for the forced-command probe.
"""

from __future__ import annotations

import io
import os
import socket
import subprocess
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import paramiko
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from paramiko.common import (
    AUTH_FAILED,
    AUTH_SUCCESSFUL,
    OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED,
    OPEN_SUCCEEDED,
)
from pydantic import SecretStr, ValidationError

from luma.connectors import Capability, ResultStatus, Target
from luma.connectors.ssh import (
    SERVER_CATALOG,
    SshConnection,
    SshConnector,
    SshProbeClient,
    build_ssh_connector,
    parse_probe_output,
)

PROBE = Path(__file__).resolve().parents[2] / "deploy" / "server-probe" / "luma-probe"


def _ed25519() -> tuple[str, paramiko.Ed25519Key]:
    pem = (
        Ed25519PrivateKey.generate()
        .private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.OpenSSH,
            serialization.NoEncryption(),
        )
        .decode()
    )
    return pem, paramiko.Ed25519Key.from_private_key(io.StringIO(pem))


def _pinned(key: paramiko.PKey) -> str:
    return f"{key.get_name()} {key.get_base64()}"


@dataclass
class ProbeServer:
    host_key: paramiko.Ed25519Key
    client_key: paramiko.PKey
    port: int = 0
    commands: list[str] = field(default_factory=list)
    _sock: socket.socket | None = None

    def start(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("127.0.0.1", 0))
        sock.listen(8)
        self._sock = sock
        self.port = sock.getsockname()[1]
        threading.Thread(target=self._serve, daemon=True).start()

    def stop(self) -> None:
        if self._sock is not None:
            self._sock.close()

    def _serve(self) -> None:
        assert self._sock is not None
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        server = self

        class Interface(paramiko.ServerInterface):
            def __init__(self) -> None:
                self.event = threading.Event()
                self.command = ""

            def get_allowed_auths(self, username: str) -> str:
                return "publickey"

            def check_auth_publickey(self, username: str, key: paramiko.PKey) -> int:
                ok = username == "luma-probe" and key == server.client_key
                return AUTH_SUCCESSFUL if ok else AUTH_FAILED

            def check_channel_request(self, kind: str, chanid: int) -> int:
                return (
                    OPEN_SUCCEEDED if kind == "session" else OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED
                )

            def check_channel_exec_request(self, channel: Any, command: bytes) -> bool:
                self.command = command.decode()
                self.event.set()
                return True

        transport = paramiko.Transport(conn)
        transport.add_server_key(self.host_key)
        iface = Interface()
        try:
            transport.start_server(server=iface)
            channel = transport.accept(5)
            if channel is None or not iface.event.wait(5):
                return
            self.commands.append(iface.command)
            done = subprocess.run(
                ["/bin/sh", str(PROBE)],
                env={"SSH_ORIGINAL_COMMAND": iface.command, "PATH": os.defpath},
                capture_output=True,
                timeout=10,
                check=False,
            )
            channel.sendall(done.stdout)
            channel.send_exit_status(done.returncode)
            channel.close()
        except (paramiko.SSHException, EOFError, OSError):
            return
        finally:
            transport.close()


@pytest.fixture
def server() -> Iterator[tuple[ProbeServer, str]]:
    _, host_key = _ed25519()
    client_pem, client_key = _ed25519()
    probe = ProbeServer(host_key=host_key, client_key=client_key)
    probe.start()
    yield probe, client_pem
    probe.stop()


def _connector(probe: ProbeServer, pem: str, **overrides: Any) -> SshConnector:
    host_keys = overrides.pop("host_keys", {"127.0.0.1": _pinned(probe.host_key)})
    client = SshProbeClient(
        user="luma-probe",
        private_key=SecretStr(pem),
        host_keys=host_keys,
        port=probe.port,
        timeout_seconds=5,
    )
    return SshConnector(client)


TARGET = Target(provider="ssh", external_id="127.0.0.1")


def test_catalog_runs_end_to_end_through_the_forced_command(
    server: tuple[ProbeServer, str],
) -> None:
    probe, pem = server
    connector = _connector(probe, pem)
    assert connector.capabilities() == {Capability.QUERY_DIAGNOSTIC}
    uptime = connector.query_diagnostic(TARGET, "uptime")
    assert uptime.status is ResultStatus.OK
    assert int(uptime.attributes["uptime_seconds"]) > 0
    assert int(uptime.attributes["cpus"]) >= 1
    memory = connector.query_diagnostic(TARGET, "memory")
    assert int(memory.attributes["memtotal_kb"]) > 0
    top = connector.query_diagnostic(TARGET, "cpu_top")
    assert top.status is ResultStatus.OK
    assert all(" " not in value for value in top.attributes.values())
    assert probe.commands == ["uptime", "memory", "cpu_top"]


def test_unknown_or_injected_templates_never_reach_the_server(
    server: tuple[ProbeServer, str],
) -> None:
    probe, pem = server
    connector = _connector(probe, pem)
    for bad in ("uptime; id", "cat /etc/shadow", "catalog"):
        result = connector.query_diagnostic(TARGET, bad)
        assert result.status is ResultStatus.NO_DATA
    assert probe.commands == []


def test_server_side_probe_refuses_outside_catalog(server: tuple[ProbeServer, str]) -> None:
    probe, pem = server
    client = SshProbeClient(
        user="luma-probe",
        private_key=SecretStr(pem),
        host_keys={"127.0.0.1": _pinned(probe.host_key)},
        port=probe.port,
        timeout_seconds=5,
    )
    done = subprocess.run(
        ["/bin/sh", str(PROBE)],
        env={"SSH_ORIGINAL_COMMAND": "uptime && id", "PATH": os.defpath},
        capture_output=True,
        check=False,
    )
    assert done.returncode == 2
    assert done.stdout.strip() == b"error=not_in_catalog"
    assert client.knows("127.0.0.1")


def test_wrong_host_key_is_rejected(server: tuple[ProbeServer, str]) -> None:
    probe, pem = server
    _, other = _ed25519()
    connector = _connector(probe, pem, host_keys={"127.0.0.1": _pinned(other)})
    result = connector.query_diagnostic(TARGET, "uptime")
    assert result.status is ResultStatus.ERROR
    assert result.detail == "ssh probe failed"
    assert probe.commands == []


def test_unpinned_host_and_wrong_client_key_fail_closed(server: tuple[ProbeServer, str]) -> None:
    probe, pem = server
    unpinned = _connector(probe, pem).query_diagnostic(
        Target(provider="ssh", external_id="10.0.0.9"), "uptime"
    )
    assert unpinned.status is ResultStatus.ERROR
    assert unpinned.detail == "host key not pinned"
    other_pem, _ = _ed25519()
    denied = _connector(probe, other_pem).query_diagnostic(TARGET, "uptime")
    assert denied.status is ResultStatus.ERROR
    assert other_pem not in (denied.detail or "")
    assert probe.commands == []


def test_every_catalog_key_is_known_to_the_probe() -> None:
    done = subprocess.run(
        ["/bin/sh", str(PROBE)],
        env={"SSH_ORIGINAL_COMMAND": "catalog", "PATH": os.defpath},
        capture_output=True,
        check=True,
    )
    listed = set(done.stdout.decode().split("=", 1)[1].split()) - {"catalog"}
    assert listed == set(SERVER_CATALOG)
    for key in sorted(SERVER_CATALOG):
        run = subprocess.run(
            ["/bin/sh", str(PROBE)],
            env={"SSH_ORIGINAL_COMMAND": key, "PATH": os.defpath},
            capture_output=True,
            timeout=15,
            check=False,
        )
        assert run.returncode == 0, key
        attributes, _ = parse_probe_output(run.stdout.decode())
        assert attributes, key


def test_output_parser_drops_anything_outside_the_format() -> None:
    text = (
        "load1=0.5\nAWS_SECRET=abc\npassword: hunter2\nx=" + "y" * 500 + "\nunit.1=nginx.service\n"
    )
    attributes, truncated = parse_probe_output(text)
    assert attributes == {"load1": "0.5", "unit.1": "nginx.service"}
    assert not truncated
    many = "\n".join(f"k{i}=1" for i in range(80))
    attributes, truncated = parse_probe_output(many)
    assert len(attributes) == 60 and truncated


def test_settings_fail_closed() -> None:
    pem, host = _ed25519()
    base: dict[str, Any] = {
        "tenant_id": str(uuid4()),
        "private_key_ref": "env:LUMA_CONNECTOR_SECRET_SSH",
        "host_keys": {"web-01.lab": _pinned(host)},
    }
    connection = SshConnection.model_validate(base, strict=False)
    with pytest.raises(ValueError, match="private key"):
        build_ssh_connector(connection, lambda _ref: None)
    built = build_ssh_connector(connection, lambda _ref: pem.replace("\n", "\\n"))
    assert built.capabilities() == {Capability.QUERY_DIAGNOSTIC}
    with pytest.raises(ValueError, match="ed25519"):
        build_ssh_connector(connection, lambda _ref: "not a key")
    bad: dict[str, Any]
    for bad in (
        {"private_key_ref": "-----BEGIN OPENSSH PRIVATE KEY-----"},
        {"host_keys": {}},
        {"host_keys": {"bad host;rm": _pinned(host)}},
        {"user": "root; id"},
    ):
        with pytest.raises(ValidationError):
            SshConnection.model_validate(dict(base, **bad), strict=False)
    with pytest.raises(ValueError, match="host key"):
        build_ssh_connector(
            SshConnection.model_validate(
                dict(base, host_keys={"web-01.lab": "ssh-ed25519 " + "!" * 60}), strict=False
            ),
            lambda _ref: pem,
        )
