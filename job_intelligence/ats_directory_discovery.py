"""Broad, public ATS-board discovery with live validation.

There is no global jobs endpoint for the supported ATS providers. The Internet
Archive CDX index provides a public directory of historically observed board
URLs; every extracted tenant is treated as an untrusted candidate and is
probed against the ATS's current public API before it can enter PostgreSQL.
"""

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from job_intelligence import models
from job_intelligence.ats_board_discovery import ATSBoardReference, _upsert_board
from job_intelligence.crawler.adapters import (
    AshbyAdapter,
    GreenhouseAdapter,
    LeverAdapter,
    SmartRecruitersAdapter,
    WorkdayAdapter,
)
from job_intelligence.crawler.adapters.base import AdapterError, HostRateLimiter
from job_intelligence.crawler.triage import is_target_tech_role
from job_intelligence.identity import board_identity, company_display_name


CDX_URL = "https://web.archive.org/cdx/search/cdx"
COMMON_CRAWL_COLLECTIONS_URL = "https://index.commoncrawl.org/collinfo.json"
DIRECTORY_VERSION = "discovery-ats-directory-4-paginated"
DIRECTORY_BATCH_SIZE = 2000
DIRECTORY_INTERVAL = timedelta(hours=1)
COMMON_CRAWL_LIMIT = 15000
COMMON_CRAWL_COLLECTION_COUNT = 3
COMMON_CRAWL_INTERVAL_SECONDS = 1.1
DIRECTORY_FETCH_CONCURRENCY = 24


_DIRECTORIES = (
    ("greenhouse", "boards.greenhouse.io/*"),
    ("greenhouse", "job-boards.greenhouse.io/*"),
    ("lever", "jobs.lever.co/*"),
    ("ashby", "jobs.ashbyhq.com/*"),
    ("smartrecruiters", "jobs.smartrecruiters.com/*/*"),
    ("workday", "*.wd*.myworkdayjobs.com/*/*/job/*"),
)

_DIRECTORY_PROVIDERS = ("greenhouse", "lever", "ashby", "smartrecruiters", "workday")
_COMMON_CRAWL_PATTERNS = {
    "greenhouse": "*.greenhouse.io/*/*",
    "lever": "jobs.lever.co/*/*",
    "ashby": "jobs.ashbyhq.com/*/*",
    "smartrecruiters": "jobs.smartrecruiters.com/*/*",
    "workday": "*.myworkdayjobs.com/*/*/job/*",
}


def extract_board_slugs(provider: str, originals: list[str]) -> list[str]:
    """Extract candidate board identities from archived official ATS URLs."""
    slugs: dict[str, str] = {}
    for original in originals:
        try:
            parsed = urlsplit(original)
        except ValueError:
            continue
        host = (parsed.hostname or "").casefold()
        if provider == "greenhouse":
            if host not in {"boards.greenhouse.io", "job-boards.greenhouse.io"}:
                continue
        elif provider == "lever":
            if host != "jobs.lever.co":
                continue
        elif provider == "ashby":
            if host != "jobs.ashbyhq.com":
                continue
        elif provider == "smartrecruiters":
            if host != "jobs.smartrecruiters.com":
                continue
        elif provider == "workday":
            if not re.fullmatch(r"[a-z0-9-]+\.wd[0-9]+\.myworkdayjobs\.com", host):
                continue
        else:
            continue
        parts = [part for part in parsed.path.split("/") if part]
        if provider == "greenhouse":
            if len(parts) < 3 or parts[1].casefold() != "jobs":
                continue
        elif provider in {"lever", "ashby"}:
            if len(parts) < 2:
                continue
        elif provider == "smartrecruiters":
            if len(parts) < 2:
                continue
        elif provider == "workday":
            if len(parts) < 4 or parts[2].casefold() != "job" or "_" not in parts[-1]:
                continue
        slug = parts[0]
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._~-]{0,119}", slug) or slug.casefold() in {
            "embed", "search", "jobs", "company", "companies", "api"
        }:
            continue
        if provider == "workday":
            host_prefix = host.split(".", 1)[0]
            if not re.fullmatch(r"[A-Za-z0-9-]+", host_prefix) or not re.fullmatch(
                r"[A-Za-z0-9._~-]{1,119}", parts[1]
            ):
                continue
            endpoint = f"https://{host}/wday/cxs/{host_prefix}/{quote(parts[1], safe='')}/jobs"
            public_base = f"https://{host}/{quote(parts[0], safe='')}/{quote(parts[1], safe='')}"
            candidate = f"{endpoint}|{public_base}"
            # Keep an actually observed URL, but locale is not board identity.
            key = endpoint
            if key not in slugs or "/en-US/" in public_base:
                slugs[key] = candidate
            continue
        slugs.setdefault(slug.casefold(), slug)
    return sorted(slugs.values(), key=lambda value: (value.casefold(), value))


def _latest_directory_run(db: Session, provider: str) -> models.ScanRun | None:
    runs = db.scalars(select(models.ScanRun).where(
        models.ScanRun.scan_version == DIRECTORY_VERSION
    ).order_by(desc(models.ScanRun.started_at)).limit(100)).all()
    for run in runs:
        if (run.metadata_json or {}).get("provider") == provider:
            return run
    return None


def _due(run: models.ScanRun | None, now: datetime) -> bool:
    if run is None:
        return True
    if run.status == "RUNNING":
        return False
    if run.finished_at is None:
        return True
    return now - run.finished_at >= DIRECTORY_INTERVAL


async def _query_cdx(client: httpx.AsyncClient, pattern: str, *, page: int = 0) -> list[str]:
    response = await client.get(CDX_URL, params={
        "url": pattern,
        "output": "json",
        "fl": "original",
        "filter": "statuscode:200",
        "collapse": "urlkey",
        "page": page,
        "pageSize": 1,
    }, timeout=60)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        return []
    values: list[str] = []
    for row in payload:
        if isinstance(row, list) and row and isinstance(row[0], str):
            values.append(row[0])
        elif isinstance(row, str):
            values.append(row)
    return values


def _common_crawl_index_urls(payload: object, limit: int = COMMON_CRAWL_COLLECTION_COUNT) -> list[str]:
    endpoints: list[str] = []
    if not isinstance(payload, list):
        return endpoints
    for item in payload:
        if not isinstance(item, dict):
            continue
        endpoint = item.get("cdx-api") or item.get("cdx_api")
        if isinstance(endpoint, str) and endpoint.startswith("https://"):
            candidate = endpoint
        else:
            collection_id = item.get("id") or item.get("name")
            if not isinstance(collection_id, str) or not re.fullmatch(r"CC-MAIN-[0-9-]+", collection_id):
                continue
            candidate = f"https://index.commoncrawl.org/{collection_id}-index"
        if candidate not in endpoints:
            endpoints.append(candidate)
        if len(endpoints) >= limit:
            break
    return endpoints


def _common_crawl_index_url(payload: object) -> str | None:
    return next(iter(_common_crawl_index_urls(payload, limit=1)), None)


async def _latest_common_crawl_indices(client: httpx.AsyncClient) -> list[str]:
    response = await client.get(COMMON_CRAWL_COLLECTIONS_URL, timeout=60)
    response.raise_for_status()
    endpoints = _common_crawl_index_urls(response.json())
    if not endpoints:
        raise ValueError("Common Crawl collection list has no usable index")
    return endpoints


def _parse_common_crawl_rows(body: str) -> list[str]:
    values: list[str] = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and isinstance(record.get("url"), str):
            values.append(record["url"])
    return values


async def _query_common_crawl(
    client: httpx.AsyncClient,
    endpoint: str,
    pattern: str,
    *, page: int = 0,
) -> list[str]:
    # Common Crawl asks clients to sleep between index calls and avoid parallel
    # requests. Keep this source sequential even while ATS validation is fanned
    # out below.
    await asyncio.sleep(COMMON_CRAWL_INTERVAL_SECONDS)
    response = await client.get(endpoint, params={
        "url": pattern,
        "output": "json",
        "fl": "url",
        "filter": "status:200",
        "collapse": "urlkey",
        "page": page,
        "pageSize": 1,
    }, timeout=90)
    response.raise_for_status()
    if len(response.content) > 20_000_000:
        raise ValueError("Common Crawl response exceeds 20 MB safety limit")
    return _parse_common_crawl_rows(response.text)


def _adapter(provider: str, client: httpx.AsyncClient, limiter: HostRateLimiter):
    return {
        "greenhouse": GreenhouseAdapter,
        "lever": LeverAdapter,
        "ashby": AshbyAdapter,
        "smartrecruiters": SmartRecruitersAdapter,
        "workday": WorkdayAdapter,
    }[provider](client, page_size=100, limiter=limiter)


def _display_name(tenant: str, jobs: tuple) -> str:
    for job in jobs:
        payload = job.raw_payload if isinstance(job.raw_payload, dict) else {}
        for key in ("company_name", "companyName", "organizationName", "organization_name"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    if "|" in tenant:
        public_base = tenant.split("|", 1)[1]
        path_parts = [part for part in urlsplit(public_base).path.split("/") if part]
        if len(path_parts) >= 2:
            return company_display_name(f"Workday board: {path_parts[1]}", public_base)
    return re.sub(r"[-_.]+", " ", tenant).strip().title()


def _reference(provider: str, tenant: str) -> ATSBoardReference:
    if provider == "greenhouse":
        return ATSBoardReference(provider, tenant, "", f"https://job-boards.greenhouse.io/{tenant}",
            f"https://boards-api.greenhouse.io/v1/boards/{tenant}/jobs?content=true")
    if provider == "lever":
        return ATSBoardReference(provider, tenant, "", f"https://jobs.lever.co/{tenant}",
            f"https://api.lever.co/v0/postings/{tenant}?mode=json")
    if provider == "ashby":
        return ATSBoardReference(provider, tenant, "", f"https://jobs.ashbyhq.com/{tenant}",
            f"https://api.ashbyhq.com/posting-api/job-board/{tenant}")
    if provider == "smartrecruiters":
        return ATSBoardReference(provider, tenant, "", f"https://jobs.smartrecruiters.com/{tenant}",
            f"https://api.smartrecruiters.com/v1/companies/{tenant}/postings?limit=100&offset=0")
    endpoint, public_base = tenant.split("|", 1)
    return ATSBoardReference(provider, tenant, "", public_base, endpoint)


async def _page_count(client, endpoint, pattern):
    await asyncio.sleep(COMMON_CRAWL_INTERVAL_SECONDS)
    response = await client.get(endpoint, params={"url": pattern, "showNumPages": "true", "pageSize": 1}, timeout=60)
    response.raise_for_status()
    payload = response.json()
    count = payload.get("pages") if isinstance(payload, dict) else payload
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("Invalid archive page count; coverage is unverified")
    return count


async def _directory_page(client, endpoint, pattern, cursor):
    count = await _page_count(client, endpoint, pattern)
    page = int(cursor.get("next_page", 0)) % count if count else 0
    values = (await _query_cdx(client, pattern, page=page) if endpoint == CDX_URL
        else await _query_common_crawl(client, endpoint, pattern, page=page)) if count else []
    return values, {"page_count": count, "last_page": page, "next_page": (page + 1) % count if count else 0,
        "pages_fetched": int(cursor.get("pages_fetched", 0)) + bool(count), "status": "PAGE_FETCHED"}


async def discover_ats_directories(
    db: Session,
    client: httpx.AsyncClient,
    *,
    now: datetime | None = None,
    max_per_provider: int = DIRECTORY_BATCH_SIZE,
) -> dict[str, Any]:
    """Discover a rotating batch of live public ATS boards."""
    if max_per_provider < 1:
        raise ValueError("max_per_provider must be positive")
    now = now or datetime.now(timezone.utc)
    grouped: dict[str, list[str]] = {provider: [] for provider in _DIRECTORY_PROVIDERS}
    result: dict[str, Any] = {"providers": {}, "boards_checked": 0, "boards_verified": 0,
        "companies_created": 0, "queue_items_created": 0, "sources_created": 0}
    due_providers = {
        provider: _due(_latest_directory_run(db, provider), now)
        for provider in _DIRECTORY_PROVIDERS
    }
    common_crawl_indices: list[str] = []
    common_crawl_error: str | None = None
    if any(due_providers.values()):
        try:
            common_crawl_indices = await _latest_common_crawl_indices(client)
        except (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError) as exc:
            common_crawl_error = type(exc).__name__
    for provider in grouped:
        if not due_providers[provider]:
            result["providers"][provider] = {"status": "SKIPPED_THROTTLED"}
            continue
        patterns = [pattern for item_provider, pattern in _DIRECTORIES if item_provider == provider]
        previous = _latest_directory_run(db, provider)
        previous_metadata = (previous.metadata_json or {}) if previous else {}
        cursors = dict(previous_metadata.get("source_cursors", {}))
        scan = models.ScanRun(started_at=now, source="LOCAL_SCANNER", scan_version=DIRECTORY_VERSION,
            status="RUNNING", metadata_json={"provider": provider, "patterns": patterns,
                "discovery_sources": [CDX_URL, COMMON_CRAWL_COLLECTIONS_URL],
                "batch_size": max_per_provider, "source_cursors": cursors,
                "pending_boards": previous_metadata.get("pending_boards", [])})
        db.add(scan); db.commit()
        try:
            originals: list[str] = []
            source_counts: dict[str, int] = {}
            source_errors: dict[str, str] = {}
            for pattern in patterns:
                source_key = f"internet_archive:{pattern}"
                try:
                    values, cursor = await _directory_page(client, CDX_URL, pattern, cursors.get(source_key, {}))
                    originals.extend(values)
                    source_counts[f"internet_archive:{pattern}"] = len(values)
                    cursors[source_key] = cursor
                except (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError) as exc:
                    source_errors[f"internet_archive:{pattern}"] = type(exc).__name__
            if common_crawl_indices:
                pattern = _COMMON_CRAWL_PATTERNS[provider]
                for index_url in common_crawl_indices:
                    source_key = f"common_crawl:{index_url}:{pattern}"
                    try:
                        values, cursor = await _directory_page(client, index_url, pattern, cursors.get(source_key, {}))
                        originals.extend(values)
                        source_counts[f"common_crawl:{index_url}:{pattern}"] = len(values)
                        cursors[source_key] = cursor
                    except (httpx.HTTPError, ValueError, TypeError, json.JSONDecodeError) as exc:
                        source_errors[f"common_crawl:{index_url}:{pattern}"] = type(exc).__name__
            elif common_crawl_error:
                source_errors["common_crawl:collinfo"] = common_crawl_error
            slugs = list(dict.fromkeys([*previous_metadata.get("pending_boards", []),
                *extract_board_slugs(provider, originals)]))
            if slugs:
                batch_start = 0
                batch = slugs[:max_per_provider]
            else:
                batch = []
            limiter = HostRateLimiter()
            adapter = _adapter(provider, client, limiter)
            provider_result = {"status": "COMPLETED", "archive_urls": len(originals),
                "source_cursors": cursors, "pending_boards": slugs[max_per_provider:],
                "candidate_boards": len(slugs), "batch_start": batch_start if slugs else 0,
                "batch_size": len(batch), "source_counts": source_counts,
                "source_errors": source_errors, "boards_checked": 0, "boards_verified": 0,
                "boards_rejected": 0, "boards_rejected_empty": 0,
                "boards_rejected_non_tech": 0, "tech_jobs_seen": 0,
                "boards_revalidated": 0, "boards_disabled": 0,
                "companies_created": 0, "queue_items_created": 0,
                "sources_created": 0, "board_failures": {},
                "tech_role_gate": "title-based broad technical universe v1"}
            pending: list[str] = []
            existing_discovered: dict[str, models.CrawlQueueItem] = {}
            known = {board_identity(item.ats_provider, item.ats_tenant): item for item in db.scalars(
                select(models.CrawlQueueItem).where(models.CrawlQueueItem.ats_provider == provider,
                    models.CrawlQueueItem.last_result.is_distinct_from("DUPLICATE_LOCALE_BOARD"))).all()}
            for tenant in batch:
                existing = known.get(board_identity(provider, tenant))
                if existing is not None:
                    company = db.get(models.Company, existing.company_id)
                    if company is not None and (company.company_key or "").startswith("discovered-"):
                        existing_discovered[tenant] = existing
                        pending.append(tenant)
                    continue
                pending.append(tenant)

            fetch_gate = asyncio.Semaphore(DIRECTORY_FETCH_CONCURRENCY)

            async def fetch_one_with_gate(tenant: str):
                async with fetch_gate:
                    try:
                        return tenant, await adapter.fetch_page(tenant), None
                    except (AdapterError, httpx.HTTPError, ValueError, TypeError) as exc:
                        return tenant, None, type(exc).__name__

            fetched = await asyncio.gather(*(fetch_one_with_gate(tenant) for tenant in pending))
            provider_result["boards_checked"] = len(pending)
            for tenant, page, failure in fetched:
                if failure is not None:
                    provider_result["boards_rejected"] += 1
                    failures = provider_result["board_failures"]
                    failures[failure] = failures.get(failure, 0) + 1
                    # A directory candidate is not a verified queue item yet; retain failed probes.
                    provider_result["pending_boards"].append(tenant)
                    continue
                if not page.jobs:
                    provider_result["boards_rejected"] += 1
                    provider_result["boards_rejected_empty"] += 1
                    existing_item = existing_discovered.get(tenant)
                    if existing_item is not None:
                        existing_item.status = "DISABLED"
                        existing_item.last_result = "EMPTY_LIVE_BOARD"
                        provider_result["boards_disabled"] += 1
                    continue
                tech_jobs = tuple(job for job in page.jobs if is_target_tech_role(job.title))
                provider_result["tech_jobs_seen"] += len(tech_jobs)
                if not tech_jobs:
                    if not page.authoritative_complete:
                        # A mixed enterprise board's first 20 posts cannot prove it has no engineers.
                        counts = _upsert_board(db, _reference(provider, tenant), _display_name(tenant, page.jobs), now)
                        for key, value in counts.items(): provider_result[key] += value
                        provider_result["boards_verified"] += 1
                        continue
                    provider_result["boards_rejected"] += 1
                    provider_result["boards_rejected_non_tech"] += 1
                    existing_item = existing_discovered.get(tenant)
                    if existing_item is not None:
                        existing_item.status = "DISABLED"
                        existing_item.last_result = "NON_TECH_ROLE_GATE"
                        provider_result["boards_disabled"] += 1
                    continue
                existing_item = existing_discovered.get(tenant)
                if existing_item is not None:
                    if existing_item.status == "DISABLED":
                        existing_item.status = "PENDING"
                    existing_item.last_result = "TECH_ROLE_GATE_PASS"
                    provider_result["boards_revalidated"] += 1
                    provider_result["boards_verified"] += 1
                    continue
                counts = _upsert_board(db, _reference(provider, tenant), _display_name(tenant, page.jobs), now)
                for key, value in counts.items():
                    provider_result[key] += value
                provider_result["boards_verified"] += 1
            scan.metadata_json = {**scan.metadata_json, **provider_result}
            scan.candidate_count = len(slugs)
            scan.verified_count = provider_result["boards_verified"]
            scan.finished_at = datetime.now(timezone.utc)
            scan.status = "FAILED" if source_errors else "COMPLETED"
            if source_errors: scan.error_message = "Archive sources incomplete; successful page progress retained"
            provider_result["status"] = scan.status
            db.commit()
            result["providers"][provider] = provider_result
            for key in ("boards_checked", "boards_verified", "companies_created", "queue_items_created", "sources_created"):
                result[key] += provider_result[key]
        except (AdapterError, httpx.HTTPError, ValueError, TypeError) as exc:
            scan.status = "FAILED"; scan.finished_at = datetime.now(timezone.utc)
            scan.error_message = type(exc).__name__; db.commit()
            result["providers"][provider] = {"status": "FAILED", "failure_class": type(exc).__name__}
    return result
