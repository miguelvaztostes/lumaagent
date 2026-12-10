import asyncio
from uuid import uuid4

from httpx import ASGITransport, AsyncClient, Response

from luma.api.app import create_app


async def post(path: str, content: bytes, headers: dict[str, str]) -> Response:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, content=content, headers=headers)


def test_ingestion_fails_closed_when_not_configured() -> None:
    response = asyncio.run(
        post(f"/v1/ingest/{uuid4()}", b"{}", {"content-type": "application/json"})
    )
    assert response.status_code == 503

