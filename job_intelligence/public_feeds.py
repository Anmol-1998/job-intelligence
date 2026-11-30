"""Lawful, machine-readable job feeds used for broad lead discovery.

These feeds are discovery sources, not authoritative employment records. Every
lead remains a candidate until its official application page and eligibility
are verified. Feed-level throttling is intentional because the providers have
different cache and fair-use expectations.
"""

import asyncio
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import unescape
from typing import Any, Callable
from urllib.parse import quote, urlsplit

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from job_intelligence import models
from job_intelligence.ats_board_discovery import (
    discover_ats_boards_from_candidates,
    discover_verified_ats_boards,
)
from job_intelligence.ats_directory_discovery import discover_ats_directories


FeedParser = Callable[[httpx.Response], list[dict[str, str]]]


@dataclass(frozen=True)
class PublicFeed:
    key: str
    channel: str
    url: str
    attribution_url: str
    minimum_interval: timedelta
    parser: FeedParser


def _text(value: Any) -> str:
    if value is None:
        return ""
    value = unescape(re.sub(r"<[^>]+>", " ", str(value)))
    return " ".join(value.split())


def _first(record: dict[str, Any], *keys: str) -> str:
    for key in keys:
        value = record.get(key)
        if value is not None and _text(value):
            return _text(value)
    return ""


def _rss_child(element: ET.Element, *names: str) -> str:
    wanted = {name.casefold() for name in names}
    for child in list(element):
        local_name = child.tag.rsplit("}", 1)[-1].casefold()
        if local_name in wanted:
            href = child.attrib.get("href")
            raw = href or child.text or " ".join(child.itertext())
            return _text(raw)
    return ""


def _rss_external_link(element: ET.Element, source_url: str) -> str:
    """Find a direct external link embedded in a feed item's description."""
    source_host = (urlsplit(source_url).hostname or "").casefold()
    serialized = ET.tostring(element, encoding="unicode")
    for href in re.findall(r"href=[\"'](https://[^\"']+)", serialized, flags=re.I):
        if (urlsplit(href).hostname or "").casefold() != source_host:
            return unescape(href)
    return ""


def parse_rss_feed(response: httpx.Response) -> list[dict[str, str]]:
    root = ET.fromstring(response.content)
    rows: list[dict[str, str]] = []
    for element in root.iter():
        if element.tag.rsplit("}", 1)[-1].casefold() not in {"item", "entry"}:
            continue
        url = _rss_child(element, "link")
        title = _rss_child(element, "title")
        if not url or not title:
            continue
        application_url = _rss_external_link(element, url)
        company = _rss_child(element, "creator", "author", "company")
        row = {"url": application_url or url, "title": title, "company": company}
        if application_url:
            row["source_url"] = url
        rows.append(row)
    return rows


def _json_payload(response: httpx.Response) -> Any:
    payload = response.json()
    return payload


def parse_remote_ok(response: httpx.Response) -> list[dict[str, str]]:
    payload = _json_payload(response)
    if not isinstance(payload, list):
        return []
    rows = []
    for item in payload:
        if not isinstance(item, dict) or not item.get("url") or not item.get("position"):
            continue
        if item.get("legal"):
            continue
        source_url = _first(item, "url")
        application_url = _first(item, "apply_url", "applyUrl", "application_url", "applicationUrl")
        row = {
            "url": application_url or source_url,
            "title": _first(item, "position", "title"),
            "company": _first(item, "company"),
        }
        if application_url and source_url:
            row["source_url"] = source_url
        rows.append(row)
    return rows


def _jobs_array(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, dict) and isinstance(payload.get("jobs"), list):
        return [item for item in payload["jobs"] if isinstance(item, dict)]
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        return [item for item in payload["data"] if isinstance(item, dict)]
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    return []


def parse_himalayas(response: httpx.Response) -> list[dict[str, str]]:
    rows = []
    for item in _jobs_array(_json_payload(response)):
        url = _first(item, "url", "applicationLink", "applicationUrl", "applyUrl")
        title = _first(item, "title", "jobTitle", "name")
        if url and title:
            rows.append({"url": url, "title": title, "company": _first(item, "companyName", "company")})
    return rows


def parse_jobicy(response: httpx.Response) -> list[dict[str, str]]:
    rows = []
    for item in _jobs_array(_json_payload(response)):
        source_url = _first(item, "url", "jobUrl")
        application_url = _first(item, "applyUrl", "apply_url", "applicationUrl", "application_url")
        title = _first(item, "jobTitle", "title")
        if source_url and title:
            row = {"url": application_url or source_url, "title": title,
                "company": _first(item, "companyName", "company")}
            if application_url:
                row["source_url"] = source_url
            rows.append(row)
    return rows


def parse_arbeitnow(response: httpx.Response) -> list[dict[str, str]]:
    rows = []
    for item in _jobs_array(_json_payload(response)):
        source_url = _first(item, "url", "job_url")
        application_url = _first(item, "apply_url", "applyUrl", "application_url", "applicationUrl")
        title = _first(item, "title", "job_title")
        if source_url and title:
            row = {"url": application_url or source_url, "title": title,
                "company": _first(item, "company_name", "company")}
            if application_url:
                row["source_url"] = source_url
            rows.append(row)
    return rows


PUBLIC_FEEDS = (
    PublicFeed(
        key="remote-ok",
        channel="REMOTE_OK",
        url="https://remoteok.com/api",
        attribution_url="https://remoteok.com/",
        minimum_interval=timedelta(hours=1),
        parser=parse_remote_ok,
    ),
    PublicFeed(
        key="we-work-remotely-backend",
        channel="WE_WORK_REMOTELY",
        url="https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
        attribution_url="https://weworkremotely.com/remote-job-rss-feed",
        minimum_interval=timedelta(hours=1),
        parser=parse_rss_feed,
    ),
    PublicFeed(
        key="we-work-remotely-devops",
        channel="WE_WORK_REMOTELY",
        url="https://weworkremotely.com/categories/remote-devops-sysadmin-jobs.rss",
        attribution_url="https://weworkremotely.com/remote-job-rss-feed",
        minimum_interval=timedelta(hours=1),
        parser=parse_rss_feed,
    ),
    PublicFeed(
        key="remotive",
        channel="REMOTIVE",
        url="https://remotive.com/feed",
        attribution_url="https://remotive.com/remote-jobs/api",
        minimum_interval=timedelta(hours=6),
        parser=parse_rss_feed,
    ),
    PublicFeed(
        key="himalayas",
        channel="HIMALAYAS",
        url="https://himalayas.app/jobs/api?limit=20",
        attribution_url="https://himalayas.app/docs/remote-jobs-api",
        minimum_interval=timedelta(hours=24),
        parser=parse_himalayas,
    ),
    PublicFeed(
        key="jobicy",
        channel="JOBICY",
        url="https://jobicy.com/api/v2/remote-jobs?count=200&industry=engineering",
        attribution_url="https://jobicy.com/jobs-rss-feed",
        minimum_interval=timedelta(hours=1),
        parser=parse_jobicy,
    ),
    PublicFeed(
        key="arbeitnow-remote-europe",
        channel="ARBEITNOW",
        url="https://www.arbeitnow.com/api/job-board-api?remote=true",
        attribution_url="https://www.arbeitnow.com/blog/job-board-api",
        minimum_interval=timedelta(hours=1),
        parser=parse_arbeitnow,
    ),
    # WWR publishes a separate public RSS endpoint for each category. Keep the
    # target role categories separate so provenance and source yield remain
    # measurable while the candidate URL is deduplicated downstream.
    *(
        PublicFeed(
            key=f"we-work-remotely-{category}",
            channel="WE_WORK_REMOTELY",
            url=("https://weworkremotely.com/remote-jobs.rss" if slug is None
                else f"https://weworkremotely.com/categories/remote-{slug}-jobs.rss"),
            attribution_url="https://weworkremotely.com/remote-job-rss-feed",
            minimum_interval=timedelta(hours=1),
            parser=parse_rss_feed,
        )
        for category, slug in (
            ("all", None),
            ("full-stack", "full-stack-programming"),
            ("programming", "programming"),
            ("software-development", "software-development"),
            ("product", "product"),
        )
    ),
    # Remotive documents public RSS endpoints for each category. These are
    # discovery feeds only and retain the required Remotive attribution.
    *(
        PublicFeed(
            key=f"remotive-{slug}",
            channel="REMOTIVE",
            url=f"https://remotive.com/remote-jobs/feed/{slug}",
            attribution_url="https://remotive.com/remote-jobs/rss-feed",
            minimum_interval=timedelta(hours=6),
            parser=parse_rss_feed,
        )
        for slug in (
            "software-development",
            "devops",
            "engineering",
            "information-technology",
            "artificial-intelligence",
            "product-management",
        )
    ),
)


def _latest_feed_run(db: Session, feed: PublicFeed) -> models.ScanRun | None:
    runs = db.scalars(select(models.ScanRun).where(
        models.ScanRun.scan_version == "discovery-public-feed-1"
    ).order_by(desc(models.ScanRun.started_at)).limit(100)).all()
    for run in runs:
        if (run.metadata_json or {}).get("feed_key") == feed.key:
            return run
    return None


def _feed_due(run: models.ScanRun | None, feed: PublicFeed, now: datetime) -> bool:
    if run is None:
        return True
    if run.status == "RUNNING":
        return False
    if run.finished_at is None:
        return True
    return now - run.finished_at >= feed.minimum_interval


async def _fetch_feed_rows(feed: PublicFeed, client: httpx.AsyncClient) -> list[dict[str, str]]:
    """Fetch one feed, paging the public Himalayas API within its daily window."""
    url = feed.url
    rows: list[dict[str, str]] = []
    max_pages = 10 if feed.key == "himalayas" else 1
    for page_number in range(max_pages):
        response = await client.get(url)
        response.raise_for_status()
        if len(response.content) > 5_000_000:
            raise ValueError("feed response exceeds 5 MB safety limit")
        rows.extend(feed.parser(response))
        if feed.key != "himalayas":
            break
        payload = response.json()
        cursor = payload.get("nextCursor") if isinstance(payload, dict) else None
        if not cursor or page_number == max_pages - 1:
            break
        await asyncio.sleep(0.25)
        url = f"https://himalayas.app/jobs/api?limit=20&cursor={quote(str(cursor), safe='')}"
    return rows


async def discover_public_feeds(db: Session, client: httpx.AsyncClient,
                                *, now: datetime | None = None) -> dict[str, Any]:
    """Fetch due public feeds and persist each feed as an evidence-backed scan."""
    now = now or datetime.now(timezone.utc)
    results: list[dict[str, Any]] = []
    for feed in PUBLIC_FEEDS:
        previous = _latest_feed_run(db, feed)
        if not _feed_due(previous, feed, now):
            results.append({"feed": feed.key, "status": "SKIPPED_THROTTLED"})
            continue
        scan = models.ScanRun(
            started_at=now,
            source="LOCAL_SCANNER",
            scan_version="discovery-public-feed-1",
            status="RUNNING",
            metadata_json={
                "lead_source": feed.channel,
                "feed_key": feed.key,
                "feed_url": feed.url,
                "attribution_url": feed.attribution_url,
            },
        )
        db.add(scan)
        db.commit()
        try:
            rows = await _fetch_feed_rows(feed, client)
            result = ingest_feed_rows(db, scan, feed, rows)
            result["ats_board_discovery"] = await discover_verified_ats_boards(
                db, client, rows, source_channel=feed.channel, now=now
            )
            results.append(result)
        except (httpx.HTTPError, ET.ParseError, ValueError, TypeError) as exc:
            scan.status = "FAILED"
            scan.finished_at = datetime.now(timezone.utc)
            if isinstance(exc, httpx.HTTPStatusError):
                scan.error_message = f"HTTP {exc.response.status_code}"
            else:
                scan.error_message = type(exc).__name__
            db.commit()
            results.append({"feed": feed.key, "status": "FAILED", "failure_class": scan.error_message})
    backfill = await discover_ats_boards_from_candidates(db, client, now=now)
    directories = await discover_ats_directories(db, client, now=now)
    return {
        "attempted": sum(item["status"] != "SKIPPED_THROTTLED" for item in results),
        "completed": sum(item["status"] == "COMPLETED" for item in results),
        "failed": sum(item["status"] == "FAILED" for item in results),
        "throttled": sum(item["status"] == "SKIPPED_THROTTLED" for item in results),
        "feeds": results,
        "ats_board_discovery": backfill,
        "ats_directory_discovery": directories,
    }


def ingest_feed_rows(db: Session, scan: models.ScanRun, feed: PublicFeed,
                     rows: list[dict[str, str]]) -> dict[str, Any]:
    from job_intelligence.discovery import ingest_leads

    result = ingest_leads(db, rows, feed.channel, scan=scan)
    result.update({"feed": feed.key, "status": "COMPLETED", "attribution_url": feed.attribution_url})
    return result
