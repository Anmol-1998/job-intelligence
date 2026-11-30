import argparse
import asyncio
import json
import getpass
import sys
from pathlib import Path

import httpx
from sqlalchemy import func, select

from job_intelligence import models
from job_intelligence.crawler.export import export_scan_results, export_verified_shortlist
from job_intelligence.crawler.runner import CrawlRunner
from job_intelligence.db import SessionLocal
from job_intelligence.config import get_settings
from job_intelligence.crawler.google_sync import GoogleSheetsStaging
from job_intelligence.crawler.verification import plausible_job_ids_for_run, verify_exact_job
from job_intelligence.crawler.observability import configure_logging
from job_intelligence.crawler.recovery import recover_abandoned
from job_intelligence.crawler.adapters.base import HostRateLimiter
from job_intelligence.crawler.company_import import import_company_universe
from job_intelligence.security import find_user_by_email, hash_password
from job_intelligence.discovery import DEFAULT_GOOGLE_QUERIES, discover_google, google_discovery_due, import_leads
from job_intelligence.public_feeds import discover_public_feeds
from job_intelligence.operations import enqueue_daily_run, operational_health, work_operations
from job_intelligence.company_site_discovery import discover_company_site
from job_intelligence.notifications import (list_telegram_chats, send_direct_apply_notifications,
    send_telegram_direct_apply_notifications, send_telegram_test)


def create_user(email: str, display_name: str, role: str, password: str | None) -> None:
    with SessionLocal() as db:
        if find_user_by_email(db, email): raise ValueError("A user with this email already exists")
        secret = password or getpass.getpass("Temporary password (12+ characters): ")
        user = models.User(email=email.strip().casefold(), display_name=display_name.strip(),
            role=role, password_hash=hash_password(secret), is_active=True, must_change_password=False)
        db.add(user); db.commit()
        print(json.dumps({"user_id": str(user.id), "email": user.email, "role": user.role}))


def accept_current_password(email: str) -> None:
    with SessionLocal() as db:
        user = find_user_by_email(db, email)
        if user is None: raise ValueError("User not found")
        user.must_change_password = False
        db.commit()
        print(json.dumps({"email": user.email, "must_change_password": False}))


def claim_legacy_data(email: str) -> None:
    with SessionLocal() as db:
        user = find_user_by_email(db, email)
        if user is None: raise ValueError("User not found")
        counts = {}
        for model in (models.JobReview, models.ResumeVersion, models.Application):
            rows = db.scalars(select(model).where(model.user_id.is_(None))).all()
            for row in rows: row.user_id = user.id
            counts[model.__tablename__] = len(rows)
        db.commit(); print(json.dumps({"owner": user.email, "claimed": counts}, sort_keys=True))


def seed_company(name: str, provider: str, tenant: str, careers_url: str | None, priority: int) -> None:
    with SessionLocal() as db:
        company = db.scalar(select(models.Company).where(func.lower(models.Company.name) == name.casefold()))
        if company is None:
            company = models.Company(name=name, careers_url=careers_url); db.add(company); db.flush()
        tenant_owner = db.scalar(select(models.CrawlQueueItem).where(
            models.CrawlQueueItem.ats_provider == provider,
            models.CrawlQueueItem.ats_tenant == tenant,
            models.CrawlQueueItem.company_id != company.id,
        ))
        if tenant_owner is not None:
            raise ValueError("ATS tenant is already assigned to another company")
        item = db.scalar(select(models.CrawlQueueItem).where(models.CrawlQueueItem.company_id == company.id))
        if item is None:
            item = models.CrawlQueueItem(company_id=company.id, ats_provider=provider, ats_tenant=tenant,
                priority=priority, status="PENDING", cursor_state={}); db.add(item)
        else:
            item.ats_provider, item.ats_tenant, item.priority = provider, tenant, priority
            if item.status != "DISABLED": item.status = "PENDING"
        db.commit()


async def crawl(args) -> None:
    timeout = httpx.Timeout(args.timeout, connect=min(args.timeout, 10))
    limits = httpx.Limits(max_connections=args.concurrency, max_keepalive_connections=args.concurrency)
    headers = {"User-Agent": "AnmolCareerCrawler/0.1 (+respectful public ATS enumeration)"}
    async with httpx.AsyncClient(timeout=timeout, limits=limits, headers=headers, follow_redirects=False) as client:
        run_id = await CrawlRunner(SessionLocal, client, concurrency=args.concurrency, page_size=args.page_size).run(args.max_companies)
    with SessionLocal() as db:
        run = db.get(models.CrawlRun, run_id); assert run
        print(json.dumps({"crawl_run_id": str(run_id), "status": run.status, "metrics": run.metrics_json}, sort_keys=True))


async def google_sync(args) -> None:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=30) as client:
        staging = GoogleSheetsStaging(client, settings.google_spreadsheet_id, settings.google_access_token)
        with SessionLocal() as db:
            result = await (staging.import_company_queue(db) if args.command == "sync-queue-from-google"
                else staging.export_run(db, __import__("uuid").UUID(args.crawl_run_id)))
    print(json.dumps(result, sort_keys=True))


async def google_discovery(args) -> None:
    settings = get_settings()
    async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
        with SessionLocal() as db:
            result = await discover_google(db, client, api_key=settings.google_search_api_key,
                engine_id=settings.google_search_engine_id, queries=args.query)
    print(json.dumps(result, sort_keys=True))


async def public_feed_discovery() -> None:
    print(json.dumps(await public_feed_discovery_summary(), sort_keys=True))


async def public_feed_discovery_summary() -> dict:
    async with httpx.AsyncClient(timeout=30, follow_redirects=False,
            headers={"User-Agent": "AnmolCareerCrawler/0.1 (+lawful public feed discovery)"}) as client:
        with SessionLocal() as db:
            return await discover_public_feeds(db, client)


async def run_company_site_discovery(max_companies: int) -> dict:
    with SessionLocal() as db:
        company_ids = db.scalars(select(models.Company.id).where(
            models.Company.careers_url.is_not(None)).order_by(models.Company.name).limit(max_companies)).all()
    results = {"attempted": len(company_ids), "completed": 0, "failed": 0, "unique_leads": 0}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False,
            headers={"User-Agent": "AnmolCareerCrawler/0.1 (+lawful company-site discovery)"}) as client:
        for company_id in company_ids:
            with SessionLocal() as db:
                company = db.get(models.Company, company_id)
                try:
                    outcome = await discover_company_site(db, client, company)
                    results["completed"] += 1; results["unique_leads"] += outcome["unique_leads"]
                except Exception:
                    results["failed"] += 1
    return results


async def company_site_discovery(args) -> None:
    results = await run_company_site_discovery(args.max_companies)
    print(json.dumps(results, sort_keys=True))
    if results["failed"]: raise RuntimeError("one or more company-site discovery runs failed")


async def verify_run(args) -> None:
    run_id = __import__("uuid").UUID(args.crawl_run_id)
    result = await verify_run_id(run_id, concurrency=args.concurrency, timeout=args.timeout)
    print(json.dumps(result, sort_keys=True))


async def verify_run_id(run_id, *, concurrency: int = 4, timeout: float = 20) -> dict:
    with SessionLocal() as db:
        job_ids = plausible_job_ids_for_run(db, run_id)
    semaphore = asyncio.Semaphore(concurrency)
    limiter = HostRateLimiter()
    counts = {}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False,
            headers={"User-Agent": "AnmolCareerCrawler/0.1 (+exact requisition verification)"}) as client:
        async def one(job_id):
            async with semaphore:
                with SessionLocal() as db: return await verify_exact_job(db, client, job_id, limiter, run_id)
        for result in await asyncio.gather(*(one(job_id) for job_id in dict.fromkeys(job_ids))):
            counts[result.status] = counts.get(result.status, 0) + 1
    return {"jobs_attempted": len(set(job_ids)), "statuses": counts}


async def postprocess_run_id(run_id, args, summary: dict) -> dict:
    """Verify, export, and notify positive results from a terminal crawl run."""
    status = summary["status"]
    if status not in ("COMPLETED", "PARTIAL"):
        raise RuntimeError("crawl did not complete; verification and exports were skipped")
    if status == "PARTIAL":
        summary["warning"] = (
            "Some company boards failed. Positive observations will still be verified, "
            "exported, and notified; failed boards were not used for closure reconciliation."
        )
    verification = await verify_run_id(run_id, concurrency=args.verification_concurrency,
        timeout=args.verification_timeout)
    short_id = str(run_id)[:8]
    all_path = args.export_dir / f"scan-results-{short_id}.csv"
    shortlist_path = args.export_dir / f"verified-shortlist-{short_id}.csv"
    with SessionLocal() as db:
        all_count = export_scan_results(db, run_id, all_path)
        shortlist_count = export_verified_shortlist(db, run_id, shortlist_path)
    summary["verification"] = verification
    summary["exports"] = {"scan_results": {"path": str(all_path), "rows": all_count},
        "verified_shortlist": {"path": str(shortlist_path), "rows": shortlist_count}}
    summary["notifications"] = {
        "telegram": await send_telegram_direct_apply_notifications(run_id),
        "email": await send_direct_apply_notifications(run_id),
    }
    return summary


async def postprocess_existing_run(args) -> dict:
    """Catch up a completed or partial run whose post-processing was interrupted."""
    run_id = __import__("uuid").UUID(args.crawl_run_id)
    with SessionLocal() as db:
        run = db.get(models.CrawlRun, run_id)
        if run is None:
            raise ValueError("crawl run not found")
        summary = {"crawl_run_id": str(run_id), "status": run.status,
            "crawl_metrics": run.metrics_json, "verification": None, "exports": None}
    result = await postprocess_run_id(run_id, args, summary)
    print(json.dumps(result, sort_keys=True))
    return result


async def daily_run(args) -> dict:
    discovery_summary = None
    if getattr(args, "discover_sources", False):
        # Company-site discovery is a sequential, polite fallback. The broad
        # ATS directory handles high-volume board expansion; keep this slower
        # source bounded so it cannot starve the 30-minute crawl cadence.
        site_limit = 25 if args.max_companies == 0 else min(args.max_companies, 25)
        sites = await run_company_site_discovery(site_limit)
        feeds = await public_feed_discovery_summary()
        google = {"status": "SKIPPED_NOT_CONFIGURED"}
        settings = get_settings()
        if settings.google_search_api_key and settings.google_search_engine_id:
            with SessionLocal() as db:
                due = google_discovery_due(db)
            if due:
                async with httpx.AsyncClient(timeout=30, follow_redirects=False) as search_client:
                    with SessionLocal() as db:
                        try:
                            google = await discover_google(db, search_client,
                                api_key=settings.google_search_api_key,
                                engine_id=settings.google_search_engine_id,
                                queries=list(DEFAULT_GOOGLE_QUERIES))
                        except Exception as exc:
                            google = {"status": "FAILED", "failure_class": type(exc).__name__}
            else:
                google = {"status": "SKIPPED_THROTTLED", "minimum_interval_hours": 6}
        discovery_summary = {"company_sites": sites, "public_feeds": feeds, "google_search": google}
    with SessionLocal() as db:
        recovery = recover_abandoned(db, older_than_minutes=args.recovery_minutes)
    timeout = httpx.Timeout(args.timeout, connect=min(args.timeout, 10))
    limits = httpx.Limits(max_connections=args.concurrency, max_keepalive_connections=args.concurrency)
    headers = {"User-Agent": "AnmolCareerCrawler/0.1 (+respectful public ATS enumeration)"}
    async with httpx.AsyncClient(timeout=timeout, limits=limits, headers=headers, follow_redirects=False) as client:
        run_id = await CrawlRunner(SessionLocal, client, concurrency=args.concurrency,
            page_size=args.page_size).run(args.max_companies)
    with SessionLocal() as db:
        run = db.get(models.CrawlRun, run_id); assert run
        status, metrics = run.status, run.metrics_json
    summary = {"crawl_run_id": str(run_id), "status": status, "recovery": recovery,
        "discovery": discovery_summary, "crawl_metrics": metrics, "verification": None, "exports": None}
    try:
        summary = await postprocess_run_id(run_id, args, summary)
    except RuntimeError:
        print(json.dumps(summary, sort_keys=True))
        raise
    print(json.dumps(summary, sort_keys=True))
    return summary


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser(prog="career-crawler")
    sub = parser.add_subparsers(dest="command", required=True)
    seed = sub.add_parser("seed-company")
    seed.add_argument("name"); seed.add_argument("provider", choices=("greenhouse", "lever", "ashby", "workday", "smartrecruiters", "successfactors")); seed.add_argument("tenant")
    seed.add_argument("--careers-url"); seed.add_argument("--priority", type=int, default=100)
    run = sub.add_parser("crawl")
    run.add_argument("--max-companies", type=int, default=0,
        help="maximum due companies; 0 scans the entire due queue")
    run.add_argument("--concurrency", type=int, default=12)
    run.add_argument("--page-size", type=int, default=100); run.add_argument("--timeout", type=float, default=20)
    export = sub.add_parser("export-scan-results")
    export.add_argument("crawl_run_id"); export.add_argument("destination", type=Path)
    shortlist = sub.add_parser("export-verified-shortlist")
    shortlist.add_argument("crawl_run_id"); shortlist.add_argument("destination", type=Path)
    universe = sub.add_parser("import-company-universe")
    universe.add_argument("source", type=Path)
    leads = sub.add_parser("import-discovery-leads")
    leads.add_argument("file", type=Path); leads.add_argument("--source", dest="lead_source", required=True)
    search = sub.add_parser("discover-google")
    search.add_argument("--query", action="append", required=True)
    sub.add_parser("discover-public-feeds")
    sub.add_parser("telegram-chats")
    sub.add_parser("telegram-test")
    sub.add_parser("telegram-send")
    sites = sub.add_parser("discover-company-sites"); sites.add_argument("--max-companies", type=int, default=25)
    worker = sub.add_parser("work-operations"); worker.add_argument("--max-jobs", type=int, default=10)
    scheduled = sub.add_parser("enqueue-daily-run"); scheduled.add_argument("--max-companies", type=int, default=0)
    health = sub.add_parser("health-check"); health.add_argument("--max-success-age-hours", type=int, default=26)
    sub.add_parser("sync-queue-from-google")
    google_export = sub.add_parser("sync-run-to-google"); google_export.add_argument("crawl_run_id")
    verify = sub.add_parser("verify-run"); verify.add_argument("crawl_run_id")
    verify.add_argument("--concurrency", type=int, default=4); verify.add_argument("--timeout", type=float, default=20)
    process = sub.add_parser("postprocess-run")
    process.add_argument("crawl_run_id")
    process.add_argument("--verification-concurrency", type=int, default=4)
    process.add_argument("--verification-timeout", type=float, default=20)
    process.add_argument("--export-dir", type=Path, default=Path("exports"))
    daily = sub.add_parser("daily-run")
    daily.add_argument("--max-companies", type=int, default=0,
        help="maximum due companies; 0 scans the entire due queue")
    daily.add_argument("--concurrency", type=int, default=12)
    daily.add_argument("--page-size", type=int, default=100)
    daily.add_argument("--timeout", type=float, default=20)
    daily.add_argument("--verification-concurrency", type=int, default=4)
    daily.add_argument("--verification-timeout", type=float, default=20)
    daily.add_argument("--recovery-minutes", type=int, default=30)
    daily.add_argument("--export-dir", type=Path, default=Path("exports"))
    daily.add_argument("--discover-sources", action="store_true")
    recover = sub.add_parser("recover"); recover.add_argument("--older-than-minutes", type=int, default=30)
    user = sub.add_parser("create-user"); user.add_argument("email"); user.add_argument("display_name")
    user.add_argument("--role", choices=("ADMIN", "USER"), default="USER"); user.add_argument("--password")
    current_password = sub.add_parser("accept-current-password"); current_password.add_argument("email")
    claim = sub.add_parser("claim-legacy-data"); claim.add_argument("email")
    args = parser.parse_args()
    if args.command == "seed-company": seed_company(args.name, args.provider, args.tenant, args.careers_url, args.priority)
    elif args.command == "crawl": asyncio.run(crawl(args))
    elif args.command in ("export-scan-results", "export-verified-shortlist"):
        import uuid
        exporter = export_scan_results if args.command == "export-scan-results" else export_verified_shortlist
        with SessionLocal() as db: print(exporter(db, uuid.UUID(args.crawl_run_id), args.destination))
    elif args.command == "verify-run": asyncio.run(verify_run(args))
    elif args.command == "postprocess-run":
        try: asyncio.run(postprocess_existing_run(args))
        except (RuntimeError, ValueError) as exc:
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "daily-run":
        try: asyncio.run(daily_run(args))
        except RuntimeError as exc:
            print(json.dumps({"error": str(exc)}), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "recover":
        with SessionLocal() as db: print(json.dumps(recover_abandoned(db, older_than_minutes=args.older_than_minutes), sort_keys=True))
    elif args.command == "import-company-universe":
        with SessionLocal() as db: print(json.dumps(import_company_universe(db, args.source), sort_keys=True))
    elif args.command == "import-discovery-leads":
        with SessionLocal() as db: print(json.dumps(import_leads(db, args.file, args.lead_source), sort_keys=True))
    elif args.command == "discover-google": asyncio.run(google_discovery(args))
    elif args.command == "discover-public-feeds": asyncio.run(public_feed_discovery())
    elif args.command == "telegram-chats": print(json.dumps(asyncio.run(list_telegram_chats()), sort_keys=True))
    elif args.command == "telegram-test": print(json.dumps(asyncio.run(send_telegram_test()), sort_keys=True))
    elif args.command == "telegram-send": print(json.dumps(
        asyncio.run(send_telegram_direct_apply_notifications()), sort_keys=True))
    elif args.command == "discover-company-sites":
        try: asyncio.run(company_site_discovery(args))
        except RuntimeError as exc: print(json.dumps({"error": str(exc)}), file=sys.stderr); raise SystemExit(1) from exc
    elif args.command == "work-operations": print(json.dumps({"processed": asyncio.run(work_operations(args.max_jobs))}))
    elif args.command == "enqueue-daily-run": print(json.dumps({"operation_id": str(enqueue_daily_run(
        requested_by_user_id=None, max_companies=args.max_companies))}))
    elif args.command == "health-check":
        result, healthy = operational_health(args.max_success_age_hours); print(json.dumps(result, sort_keys=True))
        if not healthy: raise SystemExit(1)
    elif args.command == "create-user": create_user(args.email, args.display_name, args.role, args.password)
    elif args.command == "accept-current-password": accept_current_password(args.email)
    elif args.command == "claim-legacy-data": claim_legacy_data(args.email)
    else: asyncio.run(google_sync(args))


if __name__ == "__main__":
    main()
