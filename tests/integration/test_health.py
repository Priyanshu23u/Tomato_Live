import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health_and_metrics(client: AsyncClient):
    resp = await client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["postgres"] == "ok"
    assert data["redis"] == "ok"

    m_resp = await client.get("/metrics")
    assert m_resp.status_code == 200
    assert "counters" in m_resp.json()
