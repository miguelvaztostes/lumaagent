"""Bearer token registry and the static workspace UI (no database needed)."""

import json
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from luma.api.app import create_app
from luma.api.auth import TokenGrant, TokenRegistry, token_digest
from luma.api.ui import CSS, HTML, JS
from luma.workspace import Principal, Role

TENANT = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
TOKEN = "t" * 40


def grant(**overrides: object) -> dict[str, object]:
    values: dict[str, object] = {
        "sha256": token_digest(TOKEN),
        "tenant_id": str(TENANT),
        "subject": "ana@a",
        "roles": ["viewer"],
    }
    values.update(overrides)
    return values


def test_registry_resolves_principal_from_digest_only() -> None:
    registry = TokenRegistry([TokenGrant.model_validate(grant(), strict=False)])
    principal = registry.authenticate(TOKEN)
    assert principal == Principal(tenant_id=TENANT, subject="ana@a", roles=frozenset({Role.VIEWER}))
    for bad in ("", "t" * 39, "u" * 40, "t" * 39 + "\n", "t" * 600):
        assert registry.authenticate(bad) is None


def test_roles_imply_viewer_but_not_responder() -> None:
    viewer = Principal(tenant_id=TENANT, subject="a", roles=frozenset({Role.VIEWER}))
    responder = Principal(tenant_id=TENANT, subject="b", roles=frozenset({Role.RESPONDER}))
    assert viewer.has(Role.VIEWER) and not viewer.has(Role.RESPONDER)
    assert responder.has(Role.VIEWER) and responder.has(Role.RESPONDER)


def test_registry_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LUMA_API_TOKENS", raising=False)
    assert TokenRegistry.from_environment() is None
    monkeypatch.setenv("LUMA_API_TOKENS", json.dumps([grant()]))
    registry = TokenRegistry.from_environment()
    assert registry is not None and registry.authenticate(TOKEN) is not None
    monkeypatch.setenv("LUMA_API_TOKENS", json.dumps(grant()))
    with pytest.raises(ValueError, match="JSON list"):
        TokenRegistry.from_environment()
    for bad in (
        grant(sha256=TOKEN),
        grant(roles=[]),
        grant(roles=["admin"]),
        grant(subject="a b"),
        grant(extra="x"),
    ):
        monkeypatch.setenv("LUMA_API_TOKENS", json.dumps([bad]))
        with pytest.raises(ValidationError):
            TokenRegistry.from_environment()


def test_ui_is_served_with_strict_headers() -> None:
    client = TestClient(create_app())
    for path, media in (
        ("/workspace", "text/html"),
        ("/workspace/console.css", "text/css"),
        ("/workspace/console.js", "text/javascript"),
    ):
        response = client.get(path)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith(media)
        csp = response.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "script-src 'self'" in csp
        assert "unsafe-inline" not in csp
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["cache-control"] == "no-store"
    page = client.get("/workspace").text
    assert "<script>" not in page and "style=" not in page


def test_ui_script_never_builds_markup_from_data() -> None:
    assert "innerHTML" not in JS and "outerHTML" not in JS
    assert "insertAdjacentHTML" not in JS and "eval(" not in JS
    assert "textContent" in JS
    assert 'credentials: "omit"' in JS
    assert "localStorage" not in JS
    assert "new Function" not in JS and "document.write" not in JS


def test_console_page_has_no_inline_script_or_style() -> None:
    # The CSP forbids inline code; the page must load everything from its own origin.
    assert "<script>" not in HTML and "<script " in HTML
    assert 'src="/workspace/console.js"' in HTML
    assert 'href="/workspace/console.css"' in HTML
    assert " style=" not in HTML and " on" + "click=" not in HTML
    assert "@import" not in CSS and "url(http" not in CSS


def test_core_roles_translate_fail_closed() -> None:
    from luma.workspace.core_roles import roles_from_core

    assert roles_from_core(["Owner"]) == {Role.RESPONDER}
    assert roles_from_core(["Technician", "Commercial"]) == {Role.RESPONDER, Role.VIEWER}
    assert roles_from_core(["Commercial"]) == {Role.VIEWER}
    assert roles_from_core(["CustomerViewer"]) == frozenset()
    assert roles_from_core(["owner", "root", ""]) == frozenset()


def test_grants_accept_core_roles_and_reject_unknown() -> None:
    admin = TokenGrant.model_validate(grant(roles=["Admin"]), strict=False)
    assert admin.roles == {Role.RESPONDER}
    mixed = TokenGrant.model_validate(grant(roles=["viewer", "Commercial"]), strict=False)
    assert mixed.roles == {Role.VIEWER}
    for roles in (["CustomerViewer"], ["superuser"], ["Admin", "root"]):
        with pytest.raises(ValidationError):
            TokenGrant.model_validate(grant(roles=roles), strict=False)


def test_brand_assets_are_served_from_a_fixed_allowlist() -> None:
    client = TestClient(create_app())
    for name in ("luma-logo.png", "luma-mark.png"):
        response = client.get(f"/workspace/brand/{name}")
        assert response.status_code == 200
        assert response.headers["content-type"] == "image/png"
        assert response.content.startswith(b"\x89PNG")
        assert response.headers["x-content-type-options"] == "nosniff"
    for name in ("../ui.py", "console.js", "luma-logo.svg"):
        assert client.get(f"/workspace/brand/{name}").status_code == 404
    assert 'src="/workspace/brand/luma-logo.png"' in HTML


def test_console_uses_luma_panel_tokens_and_supports_embedding() -> None:
    for token in ("--background:#06111F", "--brand-green:#35CA83", "--border-strong:#536D8E"):
        assert token in CSS
    assert "html[data-embed] .side{display:none}" in CSS
    assert 'get("embed") === "1"' in JS
    assert 'id="embed-nav"' in HTML
