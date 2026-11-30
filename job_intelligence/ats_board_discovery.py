"""Discover and queue official ATS boards found in public job feeds.

Aggregators are useful for breadth but are not authoritative job sources. When
one of their records contains an exact URL on a supported public ATS, this
module validates the board through the ATS API and adds the board to the
authoritative crawl queue. Company and tenant identities are never inferred
from a company name alone.
"""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote, unquote, urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from job_intelligence import models
from job_intelligence.crawler.adapters import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
    SmartRecruitersAdapter,
    WorkdayAdapter,
)
from job_intelligence.crawler.adapters.base import AdapterError, HostRateLimiter
from job_intelligence.crawler.triage import is_target_tech_role
from job_intelligence.identity import board_identity


_SAFE_PART = re.compile(r"^[A-Za-z0-9._~-]{1,240}$")


@dataclass(frozen=True, slots=True)
class ATSBoardReference:
    provider: str
    tenant: str
    requisition_id: str
    board_url: str
    api_url: str


_ADAPTERS = {
    "greenhouse": GreenhouseAdapter,
    "lever": LeverAdapter,
    "ashby": AshbyAdapter,
    "smartrecruiters": SmartRecruitersAdapter,
    "workday": WorkdayAdapter,
}


def _parts(url: str) -> list[str]:
    return [unquote(part) for part in urlsplit(url).path.split("/") if part]


def _valid(*values: str) -> bool:
    return all(bool(value) and _SAFE_PART.fullmatch(value) for value in values)


def extract_ats_board_reference(url: str) -> ATSBoardReference | None:
    """Extract a supported ATS board identity from an exact public job URL."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    if parsed.scheme.casefold() != "https" or not parsed.hostname:
        return None
    host = parsed.hostname.casefold()
    path = _parts(url)

    if re.fullmatch(r"[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com", host):
        if len(path) >= 4 and path[2].casefold() == "job" and _valid(path[0], path[1], path[3]):
            requisition = path[-1].rsplit("_", 1)[-1]
            tenant_slug = host.split(".", 1)[0]
            if _valid(tenant_slug, requisition) and "_" in path[-1]:
                public_base = f"https://{host}/{quote(path[0], safe='')}/{quote(path[1], safe='')}"
                endpoint = f"https://{host}/wday/cxs/{quote(tenant_slug, safe='')}/{quote(path[1], safe='')}/jobs"
                return ATSBoardReference("workday", f"{endpoint}|{public_base}", requisition,
                    public_base, endpoint)

    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
        if len(path) >= 3 and path[1].casefold() == "jobs" and _valid(path[0], path[2]):
            tenant, requisition = path[0], path[2]
            return ATSBoardReference(
                "greenhouse", tenant, requisition,
                f"https://job-boards.greenhouse.io/{quote(tenant, safe='')}",
                f"https://boards-api.greenhouse.io/v1/boards/{quote(tenant, safe='')}/jobs?content=true",
            )

    if host == "jobs.lever.co":
        if len(path) >= 2 and _valid(path[0], path[1]):
            tenant, requisition = path[0], path[1]
            return ATSBoardReference(
                "lever", tenant, requisition,
                f"https://jobs.lever.co/{quote(tenant, safe='')}",
                f"https://api.lever.co/v0/postings/{quote(tenant, safe='')}?mode=json",
            )

    if host == "jobs.ashbyhq.com":
        if len(path) >= 2 and _valid(path[0], path[1]):
            tenant, requisition = path[0], path[1]
            return ATSBoardReference(
                "ashby", tenant, requisition,
                f"https://jobs.ashbyhq.com/{quote(tenant, safe='')}",
                f"https://api.ashbyhq.com/posting-api/job-board/{quote(tenant, safe='')}",
            )

    if host == "jobs.smartrecruiters.com":
        if len(path) >= 2 and _valid(path[0], path[1]):
            tenant, requisition = path[0], path[1]
            return ATSBoardReference(
                "smartrecruiters", tenant, requisition,
                f"https://jobs.smartrecruiters.com/{quote(tenant, safe='')}",
                f"https://api.smartrecruiters.com/v1/companies/{quote(tenant, safe='')}/postings?limit=100&offset=0",
            )
    return None


def _company_key(provider: str, tenant: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", f"{provider}-{tenant.casefold()}").strip("-")
    return f"discovered-{slug[:180]}"


def _upsert_board(
    db: Session,
    reference: ATSBoardReference,
    company_name: str,
    now: datetime,
) -> dict[str, int]:
    """Persist one validated board and its provenance atomically."""
    counts = {"companies_created": 0, "queue_items_created": 0, "sources_created": 0}
    queue = db.scalar(select(models.CrawlQueueItem).where(
        models.CrawlQueueItem.ats_provider == reference.provider,
        models.CrawlQueueItem.ats_tenant == reference.tenant,
    ))
    if queue is None and reference.provider == "workday":
        candidates = db.scalars(select(models.CrawlQueueItem).where(models.CrawlQueueItem.ats_provider == "workday")).all()
        queue = next((item for item in candidates if board_identity("workday", item.ats_tenant)
            == board_identity("workday", reference.tenant)), None)
    if queue is None:
        company_key = _company_key(reference.provider, reference.tenant)
        company = db.scalar(select(models.Company).where(models.Company.company_key == company_key))
        if company is None:
            company = models.Company(
                company_key=company_key,
                name=company_name,
                careers_url=reference.board_url,
            )
            db.add(company)
            db.flush()
            counts["companies_created"] = 1
        queue = models.CrawlQueueItem(
            company_id=company.id,
            ats_provider=reference.provider,
            ats_tenant=reference.tenant,
            priority=200,
            status="PENDING",
            cursor_state={},
        )
        db.add(queue)
        counts["queue_items_created"] = 1
    else:
        company = db.get(models.Company, queue.company_id)
        if company is None:
            raise ValueError("ATS queue references a missing company")

    source = db.scalar(select(models.CompanyDiscoverySource).where(
        models.CompanyDiscoverySource.company_id == company.id,
        models.CompanyDiscoverySource.ats_provider == reference.provider,
        models.CompanyDiscoverySource.ats_tenant == reference.tenant,
        models.CompanyDiscoverySource.provenance_url == reference.api_url,
    ))
    if source is None:
        db.add(models.CompanyDiscoverySource(
            company_id=company.id,
            ats_provider=reference.provider,
            ats_tenant=reference.tenant,
            provenance_url=reference.api_url,
            verification_method="PUBLIC_ATS_API",
            verified_at=now,
        ))
        counts["sources_created"] = 1
    db.commit()
    return counts


async def _board_is_verified(
    reference: ATSBoardReference,
    rows: list[dict[str, str]],
    client: httpx.AsyncClient,
    limiter: HostRateLimiter,
) -> bool:
    adapter = _ADAPTERS[reference.provider](client, page_size=100, limiter=limiter)
    page = await adapter.fetch_page(reference.tenant)
    requisitions = {job.external_requisition_id for job in page.jobs}
    if reference.requisition_id in requisitions:
        return True

    # SmartRecruiters pages can contain more than the first API page. The API
    # response already proves the company tenant exists; confirm the exact
    # public job URL before accepting it when the first page did not contain
    # the requisition.
    if reference.provider in {"smartrecruiters", "workday"}:
        for row in rows:
            if extract_ats_board_reference(row.get("url", "")) != reference:
                continue
            await limiter.wait(row["url"])
            response = await client.get(row["url"])
            if response.status_code == 200:
                return True
    return False


async def discover_verified_ats_boards(
    db: Session,
    client: httpx.AsyncClient,
    rows: list[dict[str, str]],
    *,
    source_channel: str,
    now: datetime | None = None,
    max_boards: int = 250,
) -> dict[str, int | str]:
    """Validate supported ATS links in feed rows and queue new boards.

    The cap bounds one scheduled run while the feed's next refresh provides a
    later opportunity to process additional boards. A board API is requested
    once per unique provider/tenant, even when many feed jobs point to it.
    """
    if max_boards < 1:
        raise ValueError("max_boards must be positive")
    now = now or datetime.now(timezone.utc)
    grouped: dict[tuple[str, str], list[tuple[ATSBoardReference, dict[str, str]]]] = defaultdict(list)
    non_tech_rows = 0
    for row in rows:
        reference = extract_ats_board_reference(row.get("url", ""))
        if reference is not None:
            if is_target_tech_role(row.get("title", "")):
                grouped[(reference.provider, reference.tenant)].append((reference, row))
            else:
                non_tech_rows += 1

    result: dict[str, int | str] = {
        "source": source_channel,
        "candidate_rows": len(rows),
        "supported_boards_seen": len(grouped),
        "non_tech_rows_skipped": non_tech_rows,
        "boards_checked": 0,
        "boards_verified": 0,
        "boards_rejected": 0,
        "companies_created": 0,
        "queue_items_created": 0,
        "sources_created": 0,
    }
    limiter = HostRateLimiter()
    for index, entries in enumerate(grouped.values()):
        if index >= max_boards:
            result["boards_rejected"] += 1
            continue
        reference = entries[0][0]
        result["boards_checked"] += 1
        existing = db.scalar(select(models.CrawlQueueItem).where(
            models.CrawlQueueItem.ats_provider == reference.provider,
            models.CrawlQueueItem.ats_tenant == reference.tenant,
        ))
        if existing is not None:
            counts = _upsert_board(db, reference, "", now)
            for key, value in counts.items():
                result[key] += value
            continue
        try:
            verified = await _board_is_verified(reference, [row for _, row in entries], client, limiter)
        except (AdapterError, httpx.HTTPError, ValueError, TypeError):
            verified = False
        if not verified:
            result["boards_rejected"] += 1
            continue
        company_name = next((row.get("company", "").strip() for _, row in entries if row.get("company", "").strip()), "")
        if not company_name:
            result["boards_rejected"] += 1
            continue
        counts = _upsert_board(db, reference, company_name, now)
        for key, value in counts.items():
            result[key] += value
        result["boards_verified"] += 1
    return result


async def discover_ats_boards_from_candidates(
    db: Session,
    client: httpx.AsyncClient,
    *,
    now: datetime | None = None,
    max_candidates: int = 5_000,
    max_boards: int = 250,
) -> dict[str, int | str]:
    """Backfill ATS-board discovery from candidates already in PostgreSQL."""
    if max_candidates < 1:
        raise ValueError("max_candidates must be positive")
    candidates = db.scalars(select(models.DiscoveredCandidate).where(
        models.DiscoveredCandidate.promoted_job_id.is_(None),
        models.DiscoveredCandidate.disposition.not_in(("REJECTED", "UNSUPPORTED")),
    ).order_by(models.DiscoveredCandidate.last_seen_at.desc()).limit(max_candidates)).all()
    rows = [{
        "url": candidate.discovered_url,
        "title": candidate.discovered_title or "",
        "company": candidate.discovered_company or "",
    } for candidate in candidates]
    return await discover_verified_ats_boards(
        db, client, rows, source_channel="CANDIDATE_BACKFILL", now=now, max_boards=max_boards
    )
