import uuid
import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from job_intelligence import models
from job_intelligence.crawler.company_import import PROVIDERS


class GoogleSheetsStaging:
    def __init__(self, client: httpx.AsyncClient, spreadsheet_id: str, access_token: str) -> None:
        if not access_token: raise ValueError("Google access token is required")
        self.client, self.spreadsheet_id = client, spreadsheet_id
        self.headers = {"Authorization": f"Bearer {access_token}"}
        self.base = f"https://sheets.googleapis.com/v4/spreadsheets/{spreadsheet_id}"

    async def read(self, range_name: str) -> list[list[object]]:
        response = await self.client.get(f"{self.base}/values/{range_name}", headers=self.headers)
        response.raise_for_status(); return response.json().get("values", [])

    async def append(self, range_name: str, rows: list[list[object]]) -> None:
        if not rows: return
        response = await self.client.post(f"{self.base}/values/{range_name}:append",
            params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"}, headers=self.headers,
            json={"majorDimension": "ROWS", "values": rows})
        response.raise_for_status()

    async def import_company_queue(self, db: Session) -> dict[str, int]:
        universe_values, queue_values = await self.read("CompanyUniverse!A1:X20000"), await self.read("CompanyScanQueue!A1:R20000")
        universe = _dict_rows(universe_values); queue = _dict_rows(queue_values)
        by_key = {str(row.get("company_key", "")): row for row in universe if row.get("company_key")}
        counts = {"companies": 0, "queue_items": 0}
        for row in queue:
            key = str(row.get("company_key", "")).strip()
            if not key: continue
            source = by_key.get(key, {})
            provider = str(row.get("ats_provider") or source.get("ats_provider") or "").casefold().strip()
            tenant = str(source.get("ats_tenant") or "").strip()
            if provider not in PROVIDERS or not tenant:
                continue
            company = db.scalar(select(models.Company).where(models.Company.company_key == key))
            if company is None:
                company = models.Company(company_key=key, name=str(row.get("company") or source.get("company") or key),
                    careers_url=str(row.get("canonical_careers_url") or source.get("canonical_careers_url") or "") or None)
                db.add(company); db.flush(); counts["companies"] += 1
            item = db.scalar(select(models.CrawlQueueItem).where(models.CrawlQueueItem.company_id == company.id))
            if item is None:
                priority_text = str(row.get("priority", "MEDIUM")).upper()
                priority = {"HIGH": 300, "MEDIUM": 200, "LOW": 100}.get(priority_text, 100)
                item = models.CrawlQueueItem(company_id=company.id, ats_provider=provider, ats_tenant=tenant,
                    priority=priority, status="PENDING", cursor_state={}); db.add(item); counts["queue_items"] += 1
        db.commit(); return counts

    async def export_run(self, db: Session, crawl_run_id: uuid.UUID) -> dict[str, int]:
        run = db.get(models.CrawlRun, crawl_run_id)
        if run is None: raise LookupError("crawl run not found")
        if run.status == "RUNNING" or run.finished_at is None:
            raise ValueError("cannot export an unfinished crawl run")
        existing_runs = {str(row[0]) for row in await self.read("ScanRuns!A1:A20000") if row}
        existing_results = {
            (str(row[0]), str(row[5])) for row in await self.read("ScanResults!A1:I20000")
            if len(row) > 5 and str(row[0]) != "scan_id"
        }
        scan_row = [[str(run.id), "crawler-1.0", run.started_at.isoformat(), run.finished_at.isoformat() if run.finished_at else "",
            "LOCAL_CRAWLER", run.metrics_json.get("raw_occurrences", 0), 0, 0,
            f"status={run.status}; metrics={run.metrics_json}"]]
        if str(run.id) not in existing_runs:
            await self.append("ScanRuns!A:I", scan_row)
        records = db.execute(select(models.RawJobObservation, models.Company).join(models.Company).where(
            models.RawJobObservation.crawl_run_id == crawl_run_id)).all()
        from job_intelligence.crawler.triage import triage
        output = []
        for observation, company in records:
            result = triage(observation.title_raw, observation.location_raw)
            job_key = f"{company.company_key or company.name.casefold().replace(' ', '-')}|{observation.ats_provider}|{observation.external_requisition_id}"
            if (str(run.id), job_key) in existing_results:
                continue
            output.append([str(run.id), observation.observed_at.isoformat(), observation.source_url,
                observation.title_raw, company.name,
                job_key,
                result.result_code, result.reason, not result.plausible])
        await self.append("ScanResults!A:I", output)
        return {"scan_runs": 0 if str(run.id) in existing_runs else 1, "scan_results": len(output)}


def _dict_rows(values: list[list[object]]) -> list[dict[str, object]]:
    if not values: return []
    headers = [str(value) for value in values[0]]
    return [{headers[i]: row[i] if i < len(row) else "" for i in range(len(headers))} for row in values[1:]]
