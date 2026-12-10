import asyncio

from httpx import ASGITransport, AsyncClient, Response

from luma import __version__
from luma.api.app import create_app


async def get(path: str) -> Response:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


def test_health_is_side_effect_free() -> None:
    response = asyncio.run(get("/health"))

    assert response.status_code == 200
    assert response.json() == {
        "service": "luma",
        "status": "ok",
        "version": __version__,
    }


def test_ready_is_available_without_external_dependencies() -> None:
    response = asyncio.run(get("/ready"))

    assert response.status_code == 200
    assert response.json()["status"] == "ready"

