import httpx
import pytest

from job_intelligence.crawler.adapters.greenhouse import GreenhouseAdapter

pytestmark = pytest.mark.no_db


JOBS = [{"id": i, "title": f"Backend Engineer {i}", "absolute_url": f"https://job-boards.greenhouse.io/example/jobs/{i}",
         "location": {"name": "India Remote"}, "content": f"job {i}", "updated_at": "2026-08-26T08:00:00Z"} for i in range(1, 6)]


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.mark.anyio
async def test_greenhouse_resumes_large_payload_without_losing_jobs():
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["content"] == "true"
        return httpx.Response(200, json={"jobs": JOBS})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = GreenhouseAdapter(client, page_size=2)
        first = await adapter.fetch_page("example")
        second = await adapter.fetch_page("example", first.next_cursor)
        third = await adapter.fetch_page("example", second.next_cursor)

    assert [j.external_requisition_id for page in (first, second, third) for j in page.jobs] == ["1", "2", "3", "4", "5"]
    assert first.authoritative_complete is False
    assert second.next_cursor == {"offset": 4}
    assert third.authoritative_complete is True
    assert third.next_cursor is None


@pytest.mark.anyio
async def test_remote_without_india_is_not_promoted_by_adapter():
    payload = dict(JOBS[0], location={"name": "Remote - United States"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"jobs": [payload]}))) as client:
        page = await GreenhouseAdapter(client).fetch_page("example")
    assert page.jobs[0].location == "Remote - United States"
