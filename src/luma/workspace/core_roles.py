"""Translation from the Luma core roles (luma-o11y ``CoreRoleKey``) to agent roles.

The agent will authenticate people of the main Luma platform. Their organization roles are fixed
by the core: Owner, Admin, Technician, Commercial and CustomerViewer. The mapping fails closed:
unknown keys grant nothing, and CustomerViewer grants nothing until the agent understands the
customer scope that role carries in the core.
"""

from collections.abc import Iterable
from enum import StrEnum

from luma.workspace.service import Role


class CoreRole(StrEnum):
    OWNER = "Owner"
    ADMIN = "Admin"
    TECHNICIAN = "Technician"
    COMMERCIAL = "Commercial"
    CUSTOMER_VIEWER = "CustomerViewer"


CORE_ROLE_MAP: dict[CoreRole, frozenset[Role]] = {
    CoreRole.OWNER: frozenset({Role.RESPONDER}),
    CoreRole.ADMIN: frozenset({Role.RESPONDER}),
    CoreRole.TECHNICIAN: frozenset({Role.RESPONDER}),
    CoreRole.COMMERCIAL: frozenset({Role.VIEWER}),
    CoreRole.CUSTOMER_VIEWER: frozenset(),
}


def roles_from_core(keys: Iterable[str]) -> frozenset[Role]:
    granted: set[Role] = set()
    for key in keys:
        try:
            granted |= CORE_ROLE_MAP[CoreRole(key)]
        except ValueError:
            continue
    return frozenset(granted)
