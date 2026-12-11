"""Workspace console: static HTML, CSS and JS served by the API under a strict CSP.

The console holds no data of its own. It calls the authenticated JSON API with a bearer token
kept in ``sessionStorage`` and renders every value with ``textContent`` or DOM attributes (never
``innerHTML``), so untrusted text from alerts, logs or model output cannot become markup or script.
The files live next to this module in ``console/`` and are read once at import time.
"""

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

router = APIRouter(prefix="/workspace", include_in_schema=False)

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
        "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

CONSOLE_DIR = Path(__file__).with_name("console")
HTML = (CONSOLE_DIR / "index.html").read_text(encoding="utf-8")
CSS = (CONSOLE_DIR / "console.css").read_text(encoding="utf-8")
JS = (CONSOLE_DIR / "console.js").read_text(encoding="utf-8")
# Official Luma brand (same artwork as the luma-o11y panel). Fixed allowlist: no path from the URL.
BRAND = {
    name: (CONSOLE_DIR / "brand" / name).read_bytes() for name in ("luma-logo.png", "luma-mark.png")
}


@router.get("")
def page() -> Response:
    return Response(HTML, media_type="text/html; charset=utf-8", headers=SECURITY_HEADERS)


@router.get("/console.css")
def stylesheet() -> Response:
    return Response(CSS, media_type="text/css; charset=utf-8", headers=SECURITY_HEADERS)


@router.get("/console.js")
def script() -> Response:
    return Response(JS, media_type="text/javascript; charset=utf-8", headers=SECURITY_HEADERS)


@router.get("/brand/{name}")
def brand(name: str) -> Response:
    content = BRAND.get(name)
    if content is None:
        raise HTTPException(status_code=404)
    headers = {**SECURITY_HEADERS, "Cache-Control": "public, max-age=86400"}
    return Response(content, media_type="image/png", headers=headers)
