"""SSH client bound to pinned host keys that only sends catalog keys to a forced-command probe."""

import base64
import io
import re
from collections.abc import Mapping

import paramiko
from pydantic import SecretStr

SERVER_CATALOG = frozenset(
    {
        "uptime",
        "memory",
        "disk",
        "cpu_top",
        "mem_top",
        "services_failed",
        "journal_errors",
        "oom_kills",
        "listen_ports",
    }
)
HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]{0,252}$")
HOST_KEY = re.compile(
    r"^(ssh-ed25519|ecdsa-sha2-nistp256|rsa-sha2-512|ssh-rsa) [A-Za-z0-9+/=]{40,1024}$"
)
MAX_OUTPUT_BYTES = 64 * 1024
DEFAULT_TIMEOUT_SECONDS = 8.0


class SshError(Exception):
    """Generic failure; never carries keys, host messages or probe output."""


def _host_key(value: str) -> paramiko.PKey:
    if not HOST_KEY.fullmatch(value):
        raise ValueError("invalid pinned host key")
    key_type, data = value.split(" ", 1)
    return paramiko.PKey.from_type_string(key_type, base64.b64decode(data))


class SshProbeClient:
    def __init__(
        self,
        *,
        user: str,
        private_key: SecretStr,
        host_keys: Mapping[str, str],
        port: int = 22,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> None:
        self._user = user
        self._port = port
        self._timeout = timeout_seconds
        try:
            self._pkey = paramiko.Ed25519Key.from_private_key(
                io.StringIO(private_key.get_secret_value())
            )
        except Exception as error:
            raise ValueError("ssh private key must be an unencrypted ed25519 key") from error
        self._host_keys = {host: _host_key(key) for host, key in host_keys.items()}
        for host in self._host_keys:
            if not HOST.fullmatch(host):
                raise ValueError("invalid pinned host name")

    def knows(self, host: str) -> bool:
        return host in self._host_keys

    def run(self, host: str, template: str) -> str:
        if template not in SERVER_CATALOG:
            raise SshError("template not in catalog")
        pinned = self._host_keys.get(host)
        if pinned is None:
            raise SshError("host key not pinned")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        name = host if self._port == 22 else f"[{host}]:{self._port}"
        client.get_host_keys().add(name, pinned.get_name(), pinned)
        try:
            client.connect(
                host,
                port=self._port,
                username=self._user,
                pkey=self._pkey,
                allow_agent=False,
                look_for_keys=False,
                timeout=self._timeout,
                banner_timeout=self._timeout,
                auth_timeout=self._timeout,
                channel_timeout=self._timeout,
            )
            _, stdout, _ = client.exec_command(template, timeout=self._timeout)
            data = stdout.read(MAX_OUTPUT_BYTES + 1)
            status = stdout.channel.recv_exit_status()
        except (TimeoutError, paramiko.SSHException, OSError, EOFError) as error:
            raise SshError("ssh probe failed") from error
        finally:
            client.close()
        if status == 2:
            raise SshError("template refused by server probe")
        if status != 0:
            raise SshError("server probe failed")
        return data[:MAX_OUTPUT_BYTES].decode("utf-8", errors="replace")
