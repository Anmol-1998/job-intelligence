from collections.abc import Mapping

from job_intelligence.crawler.adapters.base import BaseAdapter, ParseFailure
from job_intelligence.crawler.types import AdapterPage, RawJob


class WorkdayAdapter(BaseAdapter):
    provider = "workday"

    async def fetch_page(self, tenant: str, cursor: Mapping[str, object] | None = None) -> AdapterPage:
        try:
            endpoint, public_base = tenant.split("|", 1)
        except ValueError as exc:
            raise ParseFailure("Workday tenant must be '<cxs jobs endpoint>|<public careers base>'") from exc
        offset = int((cursor or {}).get("offset", 0))
        limit = min(self.page_size, 20)
        response = await self.request("POST", endpoint, json={"appliedFacets": {}, "limit": limit, "offset": offset, "searchText": ""})
        try:
            payload = response.json(); records = payload["jobPostings"]
            if not isinstance(records, list): raise TypeError
        except (ValueError, KeyError, TypeError) as exc:
            raise ParseFailure("Invalid Workday payload") from exc
        jobs = tuple(self._parse(public_base, record) for record in records)
        total = payload.get("total")
        next_offset = offset + len(records)
        complete = not records or len(records) < limit or (isinstance(total, int) and next_offset >= total)
        return AdapterPage(jobs, None if complete else {"offset": next_offset}, complete)

    def _parse(self, public_base: str, record: object) -> RawJob:
        if not isinstance(record, dict): raise ParseFailure("Workday job is not an object")
        path = record.get("externalPath")
        bullets = record.get("bulletFields") or []
        req_id = str(bullets[0]) if bullets else (str(path).rsplit("_", 1)[-1] if path else "")
        if not path or not req_id or not record.get("title"): raise ParseFailure("Workday job lacks exact identity fields")
        url = public_base.rstrip("/") + "/" + str(path).lstrip("/")
        description = " | ".join(str(x) for x in bullets[1:])
        return RawJob(self.provider, req_id, url, url, str(record["title"]), record.get("locationsText"),
            description, None, None, record)
