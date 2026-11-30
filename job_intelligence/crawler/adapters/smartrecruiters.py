from collections.abc import Mapping

from job_intelligence.crawler.adapters.base import BaseAdapter, ParseFailure
from job_intelligence.crawler.types import AdapterPage, RawJob


class SmartRecruitersAdapter(BaseAdapter):
    provider = "smartrecruiters"
    endpoint = "https://api.smartrecruiters.com/v1/companies/{tenant}/postings"

    async def fetch_page(self, tenant: str, cursor: Mapping[str, object] | None = None) -> AdapterPage:
        offset = int((cursor or {}).get("offset", 0)); limit = min(self.page_size, 100)
        response = await self.request("GET", self.endpoint.format(tenant=tenant), params={"limit": limit, "offset": offset})
        try:
            payload = response.json(); records = payload["content"]
            if not isinstance(records, list): raise TypeError
        except (ValueError, KeyError, TypeError) as exc: raise ParseFailure("Invalid SmartRecruiters payload") from exc
        jobs = tuple(self._parse(record) for record in records)
        next_offset = offset + len(records); total = payload.get("totalFound")
        complete = not records or len(records) < limit or (isinstance(total, int) and next_offset >= total)
        return AdapterPage(jobs, None if complete else {"offset": next_offset}, complete)

    def _parse(self, record: object) -> RawJob:
        if not isinstance(record, dict): raise ParseFailure("SmartRecruiters job is not an object")
        try: req_id, title = str(record["id"]), str(record["name"])
        except (KeyError, TypeError) as exc: raise ParseFailure("SmartRecruiters job lacks identity") from exc
        url = str(record.get("ref") or f"https://jobs.smartrecruiters.com/job/{req_id}")
        location = record.get("location") or {}
        location_text = ", ".join(str(location.get(k)) for k in ("city", "region", "country") if location.get(k)) if isinstance(location, dict) else None
        return RawJob(self.provider, req_id, url, url, title, location_text, "", None, None, record)
