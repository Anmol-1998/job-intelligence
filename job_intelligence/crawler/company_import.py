import csv
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from job_intelligence import models


PROVIDERS = {"greenhouse", "lever", "ashby", "workday", "smartrecruiters", "successfactors"}
METHODS = {"OFFICIAL_CAREERS_PAGE", "PUBLIC_ATS_API", "MANUAL_EXACT"}
REQUIRED = {"company_key", "company", "ats_provider", "ats_tenant", "provenance_url",
    "verification_method", "verified_at_utc"}


def import_company_universe(db: Session, source: Path) -> dict[str, int]:
    """Atomically import only explicitly sourced ATS tenants; never infer a tenant."""
    with source.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        missing = REQUIRED - set(reader.fieldnames or ())
        if missing:
            raise ValueError(f"missing required columns: {', '.join(sorted(missing))}")
        rows = list(reader)
    counts = {"companies_created": 0, "queue_items_created": 0, "sources_created": 0, "rows": len(rows)}
    try:
        for line_number, row in enumerate(rows, start=2):
            values = {key: (row.get(key) or "").strip() for key in REQUIRED}
            if any(not values[key] for key in REQUIRED):
                raise ValueError(f"row {line_number}: required values cannot be blank")
            provider = values["ats_provider"].casefold()
            method = values["verification_method"].upper()
            parsed = urlsplit(values["provenance_url"])
            if provider not in PROVIDERS:
                raise ValueError(f"row {line_number}: unsupported ATS provider {provider!r}")
            if method not in METHODS:
                raise ValueError(f"row {line_number}: unsupported verification method {method!r}")
            if parsed.scheme != "https" or not parsed.hostname:
                raise ValueError(f"row {line_number}: provenance_url must be an absolute HTTPS URL")
            try:
                verified_at = datetime.fromisoformat(values["verified_at_utc"].replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError(f"row {line_number}: invalid verified_at_utc") from exc
            if verified_at.tzinfo is None:
                raise ValueError(f"row {line_number}: verified_at_utc must include a timezone")

            tenant_owner = db.scalar(select(models.CrawlQueueItem).where(
                models.CrawlQueueItem.ats_provider == provider,
                models.CrawlQueueItem.ats_tenant == values["ats_tenant"],
            ))
            company = db.scalar(select(models.Company).where(models.Company.company_key == values["company_key"]))
            if company is None and tenant_owner is not None:
                owner_company = db.get(models.Company, tenant_owner.company_id)
                if owner_company is not None and owner_company.company_key is None and owner_company.name.casefold() == values["company"].casefold():
                    owner_company.company_key = values["company_key"]
                    company = owner_company
                else:
                    raise ValueError(f"row {line_number}: ATS tenant is already owned by another company")
            if company is None:
                company = models.Company(company_key=values["company_key"], name=values["company"],
                    careers_url=(row.get("canonical_careers_url") or "").strip() or None)
                db.add(company); db.flush(); counts["companies_created"] += 1
            if tenant_owner is not None and tenant_owner.company_id != company.id:
                raise ValueError(f"row {line_number}: ATS tenant is already owned by another company")
            queue = db.scalar(select(models.CrawlQueueItem).where(models.CrawlQueueItem.company_id == company.id))
            if queue is not None and (queue.ats_provider != provider or queue.ats_tenant != values["ats_tenant"]):
                raise ValueError(f"row {line_number}: existing queue identity conflicts with sourced tenant")
            if queue is None:
                priority_text = (row.get("priority") or "MEDIUM").strip().upper()
                priority = {"HIGH": 300, "MEDIUM": 200, "LOW": 100}.get(priority_text)
                if priority is None:
                    raise ValueError(f"row {line_number}: priority must be HIGH, MEDIUM, or LOW")
                db.add(models.CrawlQueueItem(company_id=company.id, ats_provider=provider,
                    ats_tenant=values["ats_tenant"], priority=priority, status="PENDING", cursor_state={}))
                counts["queue_items_created"] += 1
            existing_source = db.scalar(select(models.CompanyDiscoverySource).where(
                models.CompanyDiscoverySource.company_id == company.id,
                models.CompanyDiscoverySource.ats_provider == provider,
                models.CompanyDiscoverySource.ats_tenant == values["ats_tenant"],
                models.CompanyDiscoverySource.provenance_url == values["provenance_url"],
            ))
            if existing_source is None:
                db.add(models.CompanyDiscoverySource(company_id=company.id, ats_provider=provider,
                    ats_tenant=values["ats_tenant"], provenance_url=values["provenance_url"],
                    verification_method=method, verified_at=verified_at))
                counts["sources_created"] += 1
        db.commit()
    except Exception:
        db.rollback()
        raise
    return counts
