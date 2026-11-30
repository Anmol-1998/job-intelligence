from collections.abc import Mapping

import httpx

from job_intelligence.crawler.adapters.base import BaseAdapter, ParseFailure, RateLimited, RetryableAdapterError
from job_intelligence.crawler.types import AdapterPage, RawJob


class AshbyAdapter(BaseAdapter):
    provider = "ashby"
    endpoint = "https://api.ashbyhq.com/posting-api/job-board/{tenant}"

    async def fetch_page(self, tenant: str, cursor: Mapping[str, object] | None = None) -> AdapterPage:
        offset = int((cursor or {}).get("offset", 0))
        response = await self.request("GET", self.endpoint.format(tenant=tenant))
        try:
            records = response.json()["jobs"]
            if not isinstance(records, list):
                raise TypeError
        except (ValueError, KeyError, TypeError) as exc:
            raise ParseFailure(f"Invalid Ashby payload for {tenant}") from exc
        selected = records[offset:offset + self.page_size]
        jobs = tuple(self._parse(tenant, record) for record in selected)
        next_offset = offset + len(selected)
        complete = next_offset >= len(records)
        return AdapterPage(jobs, None if complete else {"offset": next_offset}, complete)

    def _parse(self, tenant: str, record: object) -> RawJob:
        if not isinstance(record, dict):
            raise ParseFailure("Ashby job is not an object")
        try:
            req_id, title = str(record["id"]), str(record["title"])
        except (KeyError, TypeError) as exc:
            raise ParseFailure("Ashby job lacks exact identity fields") from exc
        url = str(record.get("jobUrl") or f"https://jobs.ashbyhq.com/{tenant}/{req_id}")
        apply_url = str(record.get("applyUrl") or url)
        location = record.get("location")
        if not location and isinstance(record.get("secondaryLocations"), list):
            location = "; ".join(str(x.get("location") or "") for x in record["secondaryLocations"] if isinstance(x, dict))
        description = str(record.get("descriptionPlain") or record.get("descriptionHtml") or "")
        return RawJob(self.provider, req_id, url, apply_url, title, str(location) if location else None,
            description, None, None, record)
