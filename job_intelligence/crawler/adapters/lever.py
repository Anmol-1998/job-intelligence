from collections.abc import Mapping
from datetime import datetime, timezone

import httpx

from job_intelligence.crawler.adapters.base import BaseAdapter, ParseFailure, RateLimited, RetryableAdapterError
from job_intelligence.crawler.types import AdapterPage, RawJob


class LeverAdapter(BaseAdapter):
    provider = "lever"
    endpoint = "https://api.lever.co/v0/postings/{tenant}"

    async def fetch_page(self, tenant: str, cursor: Mapping[str, object] | None = None) -> AdapterPage:
        offset = int((cursor or {}).get("offset", 0))
        response = await self.request("GET", self.endpoint.format(tenant=tenant), params={"mode": "json"})
        try:
            records = response.json()
            if not isinstance(records, list):
                raise TypeError
        except (ValueError, TypeError) as exc:
            raise ParseFailure(f"Invalid Lever payload for {tenant}") from exc
        selected = records[offset:offset + self.page_size]
        jobs = tuple(self._parse(record) for record in selected)
        next_offset = offset + len(selected)
        complete = next_offset >= len(records)
        return AdapterPage(jobs, None if complete else {"offset": next_offset}, complete)

    def _parse(self, record: object) -> RawJob:
        if not isinstance(record, dict):
            raise ParseFailure("Lever job is not an object")
        try:
            req_id, title = str(record["id"]), str(record["text"])
            url = str(record.get("applyUrl") or record["hostedUrl"])
        except (KeyError, TypeError) as exc:
            raise ParseFailure("Lever job lacks exact identity fields") from exc
        categories = record.get("categories") or {}
        created = record.get("createdAt")
        posted = datetime.fromtimestamp(created / 1000, timezone.utc) if isinstance(created, (int, float)) else None
        description = "\n".join(str(record.get(key) or "") for key in ("descriptionPlain", "additionalPlain"))
        return RawJob(self.provider, req_id, str(record.get("hostedUrl") or url), url, title,
            categories.get("location") if isinstance(categories, dict) else None, description, posted, None, record)
