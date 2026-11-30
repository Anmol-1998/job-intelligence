import csv
import os
import uuid
from pathlib import Path

from sqlalchemy import exists, select
from sqlalchemy.orm import aliased
from sqlalchemy.orm import Session

from job_intelligence import models
from job_intelligence.crawler.triage import triage
from job_intelligence.identity import company_display_name
from job_intelligence.recommendations import select_recommendations


HEADERS = ("scan_id", "discovered_at_utc", "discovered_url", "discovered_title", "discovered_company",
           "job_key", "result_code", "reason", "expensive_research_skipped")


def _atomic_csv(destination: Path, write_rows) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.{uuid.uuid4().hex}.tmp")
    try:
        with temporary.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=HEADERS)
            writer.writeheader()
            write_rows(writer)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


def export_scan_results(db: Session, crawl_run_id: uuid.UUID, destination: Path) -> int:
    rows = db.execute(select(models.RawJobObservation, models.Company).join(
        models.Company, models.Company.id == models.RawJobObservation.company_id).where(
        models.RawJobObservation.crawl_run_id == crawl_run_id)).all()
    def write_rows(writer):
        for observation, company in rows:
            result = triage(observation.title_raw, observation.location_raw)
            writer.writerow({"scan_id": str(crawl_run_id), "discovered_at_utc": observation.observed_at.isoformat(),
                "discovered_url": observation.source_url, "discovered_title": observation.title_raw,
                "discovered_company": company_display_name(company.name, observation.source_url),
                "job_key": f"{company.company_key or company.name.casefold().replace(' ', '-')}|{observation.ats_provider}|{observation.external_requisition_id}",
                "result_code": result.result_code, "reason": result.reason,
                "expensive_research_skipped": "FALSE" if result.plausible else "TRUE"})
    _atomic_csv(destination, write_rows)
    return len(rows)


def export_verified_shortlist(db: Session, crawl_run_id: uuid.UUID, destination: Path) -> int:
    """Compatibility export of current description-backed review priorities."""
    rows = shortlist_rows(db, crawl_run_id)
    _atomic_csv(destination, lambda writer: writer.writerows(rows))
    return len(rows)


def shortlist_rows(db, crawl_run_id):
    import json
    rows = []
    for item in select_recommendations(db, run_id=crawl_run_id):
        job = item["job"]
        rows.append({"scan_id": str(crawl_run_id), "discovered_at_utc": job.first_seen_at.isoformat(),
            "discovered_url": job.canonical_url, "discovered_title": job.title,
            "discovered_company": item["company_name"], "job_key": "|".join(item["identity"]),
            "result_code": "REVIEW_PRIORITY", "reason": json.dumps(item["assessment"], ensure_ascii=False),
            "expensive_research_skipped": "FALSE"})
    return rows
