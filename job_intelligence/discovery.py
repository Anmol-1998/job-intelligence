import csv
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from sqlalchemy import select
from sqlalchemy.orm import Session

from job_intelligence import models, schemas, service
from job_intelligence.service import normalize_url


LEAD_SOURCES = {"GOOGLE_SEARCH", "LINKEDIN", "INDEED", "NAUKRI", "WELLFOUND",
    "INSTAHYRE", "CUTSHORT", "COMPANY_SITE", "REMOTE_OK", "WE_WORK_REMOTELY",
    "REMOTIVE", "HIMALAYAS", "JOBICY", "ARBEITNOW", "MANUAL", "OTHER"}

DEFAULT_GOOGLE_QUERIES = (
    '"backend engineer" Mumbai jobs',
    '"backend software engineer" Mumbai jobs',
    '"platform engineer" Mumbai jobs',
    '"software engineer II" Mumbai backend jobs',
    '"backend engineer" India jobs',
    '"backend software engineer" India jobs',
    '"platform engineer" India jobs',
    '"product engineer" India backend jobs',
    '"Java backend engineer" India jobs',
    '"Spring Boot engineer" India jobs',
    '".NET backend engineer" India jobs',
    '"Golang backend engineer" India jobs',
    '"Python backend engineer" India jobs',
    '"backend engineer" "remote worldwide" jobs',
    '"platform engineer" "remote worldwide" jobs',
    '"backend engineer" "remote Europe" jobs',
    '"backend engineer" relocation visa sponsorship Europe jobs',
    '"software engineer" relocation visa sponsorship UK backend jobs',
    '"backend engineer" relocation visa sponsorship Canada jobs',
    '"backend engineer" relocation visa sponsorship Singapore jobs',
)


def ingest_leads(db: Session, rows: list[dict], lead_source: str, metadata: dict | None = None,
                 scan: models.ScanRun | None = None) -> dict:
    lead_source = lead_source.upper()
    if lead_source not in LEAD_SOURCES:
        raise ValueError(f"unsupported lead source: {lead_source}")
    if scan is None:
        scan = models.ScanRun(started_at=datetime.now(timezone.utc), source="LOCAL_SCANNER",
            scan_version="discovery-leads-1", metadata_json={"lead_source": lead_source, **(metadata or {})})
        db.add(scan); db.commit()
    unique = {}
    source_urls = {}
    rejected = 0
    for row in rows:
        url = (row.get("url") or "").strip()
        try:
            normalized = normalize_url(url)
            if not normalized.startswith("https://"): raise ValueError
        except ValueError:
            rejected += 1
            continue
        unique.setdefault(normalized, schemas.ScanResultInput(discovered_url=url,
            discovered_title=(row.get("title") or "").strip() or None,
            discovered_company=(row.get("company") or "").strip() or None,
            result="DISCOVERED_LEAD", reason=f"Imported from permitted {lead_source} lead"))
        source_urls.setdefault(normalized, (row.get("source_url") or url).strip())
    values = list(unique.values())
    for offset in range(0, len(values), 500):
        service.add_scan_results(db, scan.id, schemas.ScanResultsRequest(results=values[offset:offset + 500]))
    for normalized, item in unique.items():
        candidate = db.scalar(select(models.DiscoveredCandidate).where(
            models.DiscoveredCandidate.normalized_url == normalized))
        db.add(models.CandidateSourceOccurrence(scan_run_id=scan.id, candidate_id=candidate.id,
            channel=lead_source, source_url=source_urls[normalized],
            discovered_at=datetime.now(timezone.utc)))
    scan.finished_at = datetime.now(timezone.utc); scan.status = "COMPLETED"
    scan.candidate_count = len(values); db.commit()
    return {"scan_run_id": str(scan.id), "source": lead_source, "rows": len(rows),
        "unique_leads": len(values), "invalid_rows": rejected, "duplicates": len(rows) - rejected - len(values)}


def import_leads(db: Session, source: Path, lead_source: str) -> dict:
    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if "url" not in (reader.fieldnames or []):
            raise ValueError("lead CSV must contain a url column")
        rows = list(reader)
    return ingest_leads(db, rows, lead_source, {"input_file": source.name})


async def discover_google(db: Session, client: httpx.AsyncClient, *, api_key: str,
                          engine_id: str, queries: list[str]) -> dict:
    if not api_key or not engine_id:
        raise RuntimeError("Google search credentials are not configured")
    if not queries or len(queries) > 20:
        raise ValueError("provide between 1 and 20 bounded search queries")
    rows = []
    scan = models.ScanRun(started_at=datetime.now(timezone.utc), source="LOCAL_SCANNER",
        scan_version="discovery-google-1", status="RUNNING",
        metadata_json={"lead_source": "GOOGLE_SEARCH", "queries": queries, "query_count": len(queries)})
    db.add(scan); db.commit()
    httpx_logger = logging.getLogger("httpx")
    previous_level = httpx_logger.level
    try:
        httpx_logger.setLevel(logging.WARNING)  # API key is a URL parameter; never log request URLs here.
        for query in queries:
            response = await client.get("https://customsearch.googleapis.com/customsearch/v1",
                params={"key": api_key, "cx": engine_id, "q": query, "num": 10, "safe": "active"})
            response.raise_for_status()
            for item in response.json().get("items", []):
                if isinstance(item, dict):
                    rows.append({"url": item.get("link", ""), "title": item.get("title", ""), "company": ""})
    except Exception as exc:
        failure = type(exc).__name__
        if isinstance(exc, httpx.HTTPStatusError): failure += f" HTTP {exc.response.status_code}"
        scan.status, scan.finished_at, scan.error_message = "FAILED", datetime.now(timezone.utc), failure
        db.commit()
        raise
    finally:
        httpx_logger.setLevel(previous_level)
    return ingest_leads(db, rows, "GOOGLE_SEARCH", scan=scan)


def google_discovery_due(db: Session, *, now: datetime | None = None,
                         minimum_interval: timedelta = timedelta(hours=6)) -> bool:
    now = now or datetime.now(timezone.utc)
    latest = db.scalar(select(models.ScanRun).where(
        models.ScanRun.scan_version == "discovery-google-1"
    ).order_by(models.ScanRun.started_at.desc()).limit(1))
    if latest is None:
        return True
    if latest.status == "RUNNING":
        return False
    if latest.finished_at is None:
        return True
    return now - latest.finished_at >= minimum_interval
