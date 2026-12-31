import asyncio
import os
from datetime import datetime
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import app


pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        os.getenv("LINKFLOW_TEST_POSTGRES") != "1",
        reason="Requer PostgreSQL de teste. Veja o README.",
    ),
]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client():
    if Settings().postgres_db != "linkflow_test":
        pytest.fail("Os testes de integração só podem gravar no banco linkflow_test.")
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as test_client,
    ):
        yield test_client


async def test_capture_and_replay_return_the_same_record(client):
    path = uuid4().hex
    first = await client.post(
        "/links", json={"url": f"https://EXAMPLE.com:443/{path}?id=3&utm_source=test#intro"}
    )
    assert first.status_code == 201
    link = first.json()
    assert UUID(link["id"])
    assert link["url"] == f"https://example.com/{path}?id=3#intro"
    assert link["domain"] == "example.com"
    assert link["status"] == "inbox"
    assert link["link_type"] == "outro"
    assert link["enrichment_status"] == "pending"
    assert link["title"] is None and link["suggested_type"] is None
    assert link["updated_at"] == link["created_at"]
    assert datetime.fromisoformat(link["created_at"]).tzinfo is not None

    duplicate = await client.post("/links", json={"url": link["url"]})
    assert duplicate.status_code == 200
    assert duplicate.json() == link


async def test_concurrent_captures_store_only_one_record(client):
    path = uuid4().hex
    url = f"https://example.com/{path}"
    workers = 8
    responses = await asyncio.gather(
        *(
            client.post("/links", json={"url": f"{url}?utm_source={index}"})
            for index in range(workers)
        )
    )

    assert sorted(response.status_code for response in responses) == [200] * (workers - 1) + [201]
    assert len({response.json()["id"] for response in responses}) == 1
    listing = await client.get("/links")
    assert listing.status_code == 200
    assert [link["url"] for link in listing.json()].count(url) == 1


async def test_invalid_url_is_not_saved(client):
    before = await client.get("/links")
    assert before.status_code == 200
    invalid = await client.post("/links", json={"url": "ftp://example.com/file"})
    assert invalid.status_code == 422
    assert (await client.get("/links")).json() == before.json()


async def test_functional_parameters_and_fragments_keep_links_distinct(client):
    url = f"https://example.com/{uuid4().hex}"
    variants = [f"{url}?id=1#a", f"{url}?id=2#a", f"{url}?id=1#b"]
    responses = [await client.post("/links", json={"url": variant}) for variant in variants]
    assert all(response.status_code == 201 for response in responses)
    assert [response.json()["url"] for response in responses] == variants
    assert len({response.json()["id"] for response in responses}) == len(variants)


async def test_list_is_sorted_newest_first_and_paginates(client):
    url = f"https://example.com/{uuid4().hex}"
    first = await client.post("/links", json={"url": f"{url}/first"})
    second = await client.post("/links", json={"url": f"{url}/second"})
    assert first.status_code == second.status_code == 201

    newest = await client.get("/links", params={"limit": 1})
    previous = await client.get("/links", params={"limit": 1, "offset": 1})
    assert newest.status_code == previous.status_code == 200
    assert newest.json() == [second.json()]
    assert previous.json() == [first.json()]
    assert (await client.get("/links", params={"limit": 101})).status_code == 422


async def test_can_inspect_enrichment_queue_via_api_filter(client):
    url = f"https://example.com/{uuid4().hex}"
    captured = await client.post("/links", json={"url": url})
    assert captured.status_code == 201
    pending = await client.get("/links", params={"enrichment_status": "pending", "limit": 1})
    assert pending.status_code == 200
    assert pending.json() == [captured.json()]
    completed = await client.get("/links", params={"enrichment_status": "completed"})
    assert completed.status_code == 200
    assert all(link["id"] != captured.json()["id"] for link in completed.json())
    assert (await client.get("/links", params={"enrichment_status": "unknown"})).status_code == 422
