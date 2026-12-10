"""Create the application role, migrate and grant least privilege (lab and pilot).

Uses ``LUMA_MIGRATION_DATABASE_URL`` (owner) and ``LUMA_DATABASE_URL`` (app role). The app role
is created without SUPERUSER and without BYPASSRLS, so row-level security always applies to it.
"""

from __future__ import annotations

import re

from prepare_test_database import (
    ensure_app_role,
    grant_app_permissions,
    required_url,
    run_migrations,
)

SAFE_ROLE = re.compile(r"^luma_[a-z0-9_]{1,40}$")


def main() -> None:
    admin_url = required_url("LUMA_MIGRATION_DATABASE_URL")
    app_url = required_url("LUMA_DATABASE_URL")
    if admin_url.database != app_url.database or admin_url.host != app_url.host:
        raise RuntimeError("admin and app URLs must target the same database")
    if not app_url.username or not SAFE_ROLE.fullmatch(app_url.username):
        raise RuntimeError("app role must match luma_[a-z0-9_]+")
    if not app_url.password or len(app_url.password) < 16:
        raise RuntimeError("app role requires a password of at least 16 characters")
    ensure_app_role(admin_url, app_url)
    run_migrations(admin_url)
    grant_app_permissions(admin_url, app_url)


if __name__ == "__main__":
    main()
