import httpx
import pytest

from job_intelligence.crawler.adapters.smartrecruiters import SmartRecruitersAdapter
from job_intelligence.crawler.adapters.successfactors import SuccessFactorsAdapter
from job_intelligence.crawler.adapters.workday import WorkdayAdapter

pytestmark = pytest.mark.no_db


@pytest.fixture
def anyio_backend(): return "asyncio"


@pytest.mark.anyio
async def test_workday_native_offset_pagination():
    async def handler(request):
        offset = int(__import__("json").loads(request.content)["offset"])
        records = [{"title": "Software Engineer II", "externalPath": f"/job/India/JR-{i}_JR{i}",
                    "bulletFields": [f"JR{i}"], "locationsText": "Pune, India"} for i in range(offset, min(offset + 20, 21))]
        return httpx.Response(200, json={"jobPostings": records, "total": 21})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        adapter = WorkdayAdapter(client, page_size=100)
        first = await adapter.fetch_page("https://example/wday/cxs/acme/site/jobs|https://example/site")
        second = await adapter.fetch_page("https://example/wday/cxs/acme/site/jobs|https://example/site", first.next_cursor)
    assert len(first.jobs) == 20 and len(second.jobs) == 1
    assert second.authoritative_complete and second.jobs[0].external_requisition_id == "JR20"


@pytest.mark.anyio
async def test_smartrecruiters_native_total():
    payload = {"totalFound": 1, "content": [{"id": "abc", "name": "Backend Engineer",
        "ref": "https://jobs.smartrecruiters.com/acme/abc", "location": {"city": "Bengaluru", "country": "India"}}]}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload))) as client:
        page = await SmartRecruitersAdapter(client).fetch_page("acme")
    assert page.authoritative_complete and page.jobs[0].location == "Bengaluru, India"


@pytest.mark.anyio
async def test_successfactors_configured_public_odata():
    payload = {"d": {"results": [{"jobReqId": "515574", "jobTitle": "Python Developer",
        "city": "Hyderabad", "country": "India", "externalApplyURL": "https://careers.example/job/515574"}]}}
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=payload))) as client:
        page = await SuccessFactorsAdapter(client).fetch_page("https://api.example/jobs|https://careers.example")
    assert page.jobs[0].external_requisition_id == "515574"
