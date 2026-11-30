import httpx
import pytest

from job_intelligence.crawler.adapters.ashby import AshbyAdapter
from job_intelligence.crawler.adapters.lever import LeverAdapter

pytestmark = pytest.mark.no_db


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.anyio
async def test_lever_exact_identity_and_resume():
    jobs = [{"id": str(i), "text": "Backend Engineer", "hostedUrl": f"https://jobs.lever.co/acme/{i}",
             "applyUrl": f"https://jobs.lever.co/acme/{i}/apply", "categories": {"location": "Bengaluru, India"},
             "descriptionPlain": "APIs", "createdAt": 1787731200000} for i in range(3)]
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=jobs))) as client:
        adapter = LeverAdapter(client, page_size=2)
        first = await adapter.fetch_page("acme")
        second = await adapter.fetch_page("acme", first.next_cursor)
    assert [job.external_requisition_id for job in first.jobs + second.jobs] == ["0", "1", "2"]
    assert second.authoritative_complete


@pytest.mark.anyio
async def test_ashby_uses_uuid_and_explicit_location():
    payload = {"jobs": [{"id": "d40ea2d5-8b9d-4168-aeee-e63387d25ba9", "title": "Software Engineer II",
        "location": "United States Remote", "jobUrl": "https://jobs.ashbyhq.com/socure/d40ea2d5-8b9d-4168-aeee-e63387d25ba9",
        "applyUrl": "https://jobs.ashbyhq.com/socure/d40ea2d5-8b9d-4168-aeee-e63387d25ba9/application", "descriptionPlain": "US only"}]}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload))) as client:
        page = await AshbyAdapter(client).fetch_page("socure")
    assert page.jobs[0].external_requisition_id == "d40ea2d5-8b9d-4168-aeee-e63387d25ba9"
    assert page.jobs[0].location == "United States Remote"
