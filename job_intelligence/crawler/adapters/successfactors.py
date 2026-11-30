from collections.abc import Mapping

from job_intelligence.crawler.adapters.base import BaseAdapter, ParseFailure
from job_intelligence.crawler.types import AdapterPage, RawJob


class SuccessFactorsAdapter(BaseAdapter):
    provider = "successfactors"

    async def fetch_page(self, tenant: str, cursor: Mapping[str, object] | None = None) -> AdapterPage:
        try: endpoint, public_base = tenant.split("|", 1)
        except ValueError as exc: raise ParseFailure("SuccessFactors tenant must be '<public OData endpoint>|<careers base>'") from exc
        offset = int((cursor or {}).get("offset", 0)); limit = min(self.page_size, 100)
        response = await self.request("GET", endpoint, params={"$top": limit, "$skip": offset, "$format": "json"})
        try:
            payload = response.json(); container = payload.get("d", payload)
            records = container.get("results", container.get("value"))
            if not isinstance(records, list): raise TypeError
        except (ValueError, AttributeError, TypeError) as exc: raise ParseFailure("Invalid SuccessFactors payload") from exc
        jobs = tuple(self._parse(public_base, record) for record in records)
        next_offset = offset + len(records); complete = not records or len(records) < limit
        return AdapterPage(jobs, None if complete else {"offset": next_offset}, complete)

    def _parse(self, public_base: str, record: object) -> RawJob:
        if not isinstance(record, dict): raise ParseFailure("SuccessFactors job is not an object")
        req_id = record.get("jobReqId") or record.get("requisitionId") or record.get("id")
        title = record.get("jobTitle") or record.get("title")
        if not req_id or not title: raise ParseFailure("SuccessFactors job lacks identity")
        url = str(record.get("externalApplyURL") or f"{public_base.rstrip('/')}/job/{req_id}")
        location = ", ".join(str(record.get(k)) for k in ("city", "state", "country") if record.get(k)) or record.get("location")
        return RawJob(self.provider, str(req_id), url, url, str(title), str(location) if location else None,
            str(record.get("jobDescription") or ""), None, None, record)
