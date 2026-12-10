"""Real TLS 1.3 handshakes on loopback with a throwaway private CA. No external hosts."""

import ssl
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Address
from pathlib import Path
from uuid import UUID

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from luma.gateway import (
    DEFAULT_CHECKS,
    CheckStatus,
    GatewayAgent,
    GatewayClient,
    GatewayProtocolError,
    GatewayRegistration,
    GatewayServer,
    TlsSocketTransport,
    client_context,
    server_context,
)

TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
KEY = b"m" * 32
ROOT = Path(__file__).parents[2] / "fixtures" / "linux_host"


def _write(path: Path, key: ec.EllipticCurvePrivateKey, cert: x509.Certificate) -> None:
    path.with_suffix(".key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    path.with_suffix(".crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))


def _ca(directory: Path, name: str) -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .sign(key, hashes.SHA256())
    )
    _write(directory / name, key, cert)
    return key, cert


def _leaf(
    directory: Path,
    name: str,
    ca: tuple[ec.EllipticCurvePrivateKey, x509.Certificate],
    usage: x509.ObjectIdentifier,
) -> None:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]))
        .issuer_name(ca[1].subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.IPAddress(IPv4Address("127.0.0.1"))]),
            critical=False,
        )
        .add_extension(x509.ExtendedKeyUsage([usage]), critical=False)
        .sign(ca[0], hashes.SHA256())
    )
    _write(directory / name, key, cert)


@pytest.fixture(scope="module")
def pki(tmp_path_factory: pytest.TempPathFactory) -> Path:
    directory = tmp_path_factory.mktemp("pki")
    ca = _ca(directory, "ca")
    rogue = _ca(directory, "rogue-ca")
    _leaf(directory, "gateway", ca, ExtendedKeyUsageOID.SERVER_AUTH)
    _leaf(directory, "luma", ca, ExtendedKeyUsageOID.CLIENT_AUTH)
    _leaf(directory, "intruder", rogue, ExtendedKeyUsageOID.CLIENT_AUTH)
    return directory


class Registry:
    def __init__(self, registration: GatewayRegistration) -> None:
        self.registration = registration

    def get(self, tenant_id: UUID, gateway_id: str) -> GatewayRegistration | None:
        reg = self.registration
        return reg if (reg.tenant_id, reg.gateway_id) == (tenant_id, gateway_id) else None


def run_through(context: ssl.SSLContext, port: int) -> CheckStatus:
    registration = GatewayRegistration(
        tenant_id=TENANT,
        gateway_id="gw-lab",
        targets=frozenset({"lab-01"}),
        allowed_checks=frozenset(DEFAULT_CHECKS),
        key_ref="env:LUMA_GATEWAY_SECRET_LAB",
        host="127.0.0.1",
        port=port,
    )
    client = GatewayClient(
        Registry(registration), lambda _: KEY, TlsSocketTransport(context, timeout_seconds=3)
    )
    return client.run(TENANT, "gw-lab", "lab-01", "load_average").status


@pytest.fixture
def server(pki: Path) -> GatewayServer:
    agent = GatewayAgent(gateway_id="gw-lab", target="lab-01", key=KEY, host_root=ROOT)
    context = server_context(pki / "ca.crt", pki / "gateway.crt", pki / "gateway.key")
    return GatewayServer(agent, context, timeout_seconds=3)


def test_mutual_tls_round_trip(pki: Path, server: GatewayServer) -> None:
    with server:
        context = client_context(pki / "ca.crt", pki / "luma.crt", pki / "luma.key")
        assert run_through(context, server.address[1]) is CheckStatus.OK


def test_client_without_certificate_is_rejected(pki: Path, server: GatewayServer) -> None:
    with server:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.load_verify_locations(cafile=str(pki / "ca.crt"))
        with pytest.raises(GatewayProtocolError):
            run_through(context, server.address[1])


def test_client_certificate_from_another_ca_is_rejected(pki: Path, server: GatewayServer) -> None:
    with server:
        context = client_context(pki / "ca.crt", pki / "intruder.crt", pki / "intruder.key")
        with pytest.raises(GatewayProtocolError):
            run_through(context, server.address[1])


def test_gateway_with_untrusted_certificate_is_rejected(pki: Path) -> None:
    agent = GatewayAgent(gateway_id="gw-lab", target="lab-01", key=KEY, host_root=ROOT)
    rogue_server = server_context(pki / "ca.crt", pki / "intruder.crt", pki / "intruder.key")
    with GatewayServer(agent, rogue_server, timeout_seconds=3) as srv:
        context = client_context(pki / "ca.crt", pki / "luma.crt", pki / "luma.key")
        with pytest.raises(GatewayProtocolError):
            run_through(context, srv.address[1])


def test_insecure_contexts_are_refused(pki: Path) -> None:
    lax = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    lax.check_hostname = False
    lax.verify_mode = ssl.CERT_NONE
    with pytest.raises(ValueError):
        TlsSocketTransport(lax)
    agent = GatewayAgent(gateway_id="gw-lab", target="lab-01", key=KEY, host_root=ROOT)
    no_client_auth = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with pytest.raises(ValueError):
        GatewayServer(agent, no_client_auth)
