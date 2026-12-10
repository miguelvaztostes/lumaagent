"""Egress guard for connector destinations.

Connector URLs come from operator configuration, never from the model or an event. Private
addresses stay allowed (customer monitoring is usually internal), but destinations that only make
sense as an SSRF target are refused: cloud metadata services, link-local, loopback outside the
lab, unspecified and multicast addresses.
"""

import ipaddress

METADATA_HOSTS = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)


def check_destination(hostname: str, *, label: str, allow_loopback: bool = False) -> None:
    host = hostname.strip().rstrip(".").lower()
    if host in METADATA_HOSTS:
        raise ValueError(f"{label} url points to a cloud metadata service")
    if host == "localhost" and not allow_loopback:
        raise ValueError(f"{label} url must not point to loopback")
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if address.is_link_local or address.is_unspecified or address.is_multicast:
        raise ValueError(f"{label} url points to a forbidden address")
    if address.is_loopback and not allow_loopback:
        raise ValueError(f"{label} url must not point to loopback")
    if address == ipaddress.ip_address("fd00:ec2::254"):
        raise ValueError(f"{label} url points to a cloud metadata service")
