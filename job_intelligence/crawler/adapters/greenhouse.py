from collections.abc import Mapping
from datetime import datetime

import httpx

from job_intelligence.crawler.adapters.base import BaseAdapter, ParseFailure, RateLimited, RetryableAdapterError
from job_intelligence.crawler.types import AdapterPage, RawJob


def _datetime(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class GreenhouseAdapter(BaseAdapter):
    provider = "greenhouse"
    endpoint = "https://boards-api.greenhouse.io/v1/boards/{tenant}/jobs"

    async def fetch_page(self, tenant: str, cursor: Mapping[str, object] | None = None) -> AdapterPage:
        offset = int((cursor or {}).get("offset", 0))
        response = await self.request("GET", self.endpoint.format(tenant=tenant), params={"content": "true"})
        try:
            payload = response.json()
            records = payload["jobs"]
            if not isinstance(records, list):
                raise TypeError("jobs is not a list")
        except (ValueError, KeyError, TypeError) as exc:
            raise ParseFailure(f"Invalid Greenhouse payload for {tenant}") from exc

        selected = records[offset:offset + self.page_size]
        jobs = tuple(self._parse_job(record) for record in selected)
        next_offset = offset + len(selected)
        complete = next_offset >= len(records)
        return AdapterPage(jobs=jobs, next_cursor=None if complete else {"offset": next_offset}, authoritative_complete=complete)

    def _parse_job(self, record: object) -> RawJob:
        if not isinstance(record, dict):
            raise ParseFailure("Greenhouse job is not an object")
        try:
            requisition_id = str(record["id"])
            title = str(record["title"]).strip()
            url = str(record["absolute_url"])
        except (KeyError, TypeError) as exc:
            raise ParseFailure("Greenhouse job lacks exact identity fields") from exc
        location = record.get("location") or {}
        location_name = location.get("name") if isinstance(location, dict) else None
        return RawJob(
            ats_provider=self.provider,
            external_requisition_id=requisition_id,
            source_url=url,
            application_url=url,
            title=title,
            location=str(location_name) if location_name else None,
            description=str(record.get("content") or ""),
            posted_at=None,
            updated_at=_datetime(record.get("updated_at")),
            raw_payload=record,
        )
