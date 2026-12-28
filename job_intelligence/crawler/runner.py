import asyncio
import logging
import uuid
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy.orm import Session, sessionmaker

from job_intelligence import models
from job_intelligence.crawler.adapters import (AshbyAdapter, GreenhouseAdapter, LeverAdapter,
    SmartRecruitersAdapter, SuccessFactorsAdapter, WorkdayAdapter)
from job_intelligence.crawler.adapters.base import AdapterError, RateLimited, RetryableAdapterError
from job_intelligence.crawler.adapters.base import AdapterMetrics, HostRateLimiter, summarize_latencies
from job_intelligence.crawler.ingestion import ingest_page
from job_intelligence.crawler.queue import checkpoint, claim_next, save_cursor
from job_intelligence.crawler.reconciliation import reconcile_complete_board

ADAPTERS = {"greenhouse": GreenhouseAdapter, "lever": LeverAdapter, "ashby": AshbyAdapter,
    "workday": WorkdayAdapter, "smartrecruiters": SmartRecruitersAdapter, "successfactors": SuccessFactorsAdapter}
QUEUE_RESCAN_INTERVAL = timedelta(minutes=30)
logger = logging.getLogger("career_crawler.runner")


class CrawlRunner:
    def __init__(self, session_factory: sessionmaker[Session], client: httpx.AsyncClient,
                 *, concurrency: int = 8, page_size: int = 100) -> None:
        if not 1 <= concurrency <= 64:
            raise ValueError("concurrency must be between 1 and 64")
        self.session_factory, self.client = session_factory, client
        self.concurrency, self.page_size = concurrency, page_size
        self.limiter = HostRateLimiter()

    async def run(self, max_companies: int | None) -> uuid.UUID:
        if max_companies is not None and max_companies < 0:
            raise ValueError("max_companies cannot be negative")
        company_limit = max_companies or None
        with self.session_factory() as db:
            run = models.CrawlRun(started_at=datetime.now(timezone.utc), status="RUNNING", metrics_json={})
            db.add(run); db.commit(); run_id = run.id
        claim_lock = asyncio.Lock()
        claimed_count = 0

        async def worker(number: int) -> tuple[Counter, list[float]]:
            nonlocal claimed_count
            worker_totals = Counter()
            worker_latencies: list[float] = []
            worker_id = f"run-{run_id}-{number}"
            while True:
                async with claim_lock:
                    if company_limit is not None and claimed_count >= company_limit:
                        break
                    with self.session_factory() as db:
                        item = claim_next(db, worker_id=worker_id)
                    if item is None:
                        break
                    claimed_count += 1
                counters, samples = await self._process(run_id, item.id, worker_id)
                worker_totals.update(counters)
                worker_latencies.extend(samples)
            return worker_totals, worker_latencies

        worker_count = self.concurrency if company_limit is None else min(self.concurrency, company_limit)
        results = await asyncio.gather(*(worker(number) for number in range(worker_count)))
        totals = Counter()
        latency_samples = []
        for counters, samples in results:
            totals.update(counters)
            latency_samples.extend(samples)
        totals["companies_attempted"] = claimed_count
        run_metrics = dict(totals)
        run_metrics.update(summarize_latencies(latency_samples))
        with self.session_factory() as db:
            run = db.get(models.CrawlRun, run_id); assert run
            run.finished_at = datetime.now(timezone.utc)
            run.status = "PARTIAL" if totals["companies_failed"] else "COMPLETED"
            run.metrics_json = run_metrics; db.commit()
        logger.info("crawl run finished", extra={"crawl_run_id": run_id, "event": "crawl_finished", "metrics": run_metrics})
        return run_id

    async def _process(self, run_id, item_id, worker_id) -> tuple[Counter, list[float]]:
        totals = Counter()
        with self.session_factory() as db:
            item = db.get(models.CrawlQueueItem, item_id); assert item
            attempt = models.CrawlAttempt(crawl_run_id=run_id, queue_item_id=item.id,
                started_at=datetime.now(timezone.utc), status="RUNNING")
            db.add(attempt); db.commit()
            attempt_id, company_id = attempt.id, item.company_id
            provider, tenant, cursor = item.ats_provider, item.ats_tenant, item.cursor_state or None
        adapter_type = ADAPTERS.get(provider)
        if not adapter_type:
            return self._fail(attempt_id, item_id, worker_id, "UNSUPPORTED_ADAPTER", provider)
        adapter = adapter_type(self.client, self.page_size, limiter=self.limiter)
        try:
            complete = False
            while not complete:
                page = await adapter.fetch_page(tenant, cursor)
                with self.session_factory() as db:
                    ingested = ingest_page(db, crawl_run_id=run_id, company_id=company_id, raw_jobs=page.jobs)
                for _, event in ingested:
                    totals["raw_occurrences"] += 1; totals[f"{event.casefold()}_jobs"] += 1
                totals["pages_completed"] += 1
                cursor, complete = page.next_cursor, page.authoritative_complete
                if not complete:
                    with self.session_factory() as db: save_cursor(db, item_id=item_id, worker_id=worker_id, cursor=cursor or {})
            with self.session_factory() as db:
                totals.update(reconcile_complete_board(db, crawl_run_id=run_id, company_id=company_id, ats_provider=provider))
                checkpoint(db, item_id=item_id, worker_id=worker_id, cursor=None, completed=True,
                    result="COMPLETE", next_scan_after=datetime.now(timezone.utc) + QUEUE_RESCAN_INTERVAL)
                attempt = db.get(models.CrawlAttempt, attempt_id); assert attempt
                attempt.finished_at, attempt.status = datetime.now(timezone.utc), "COMPLETED"
                attempt.pages_completed, attempt.raw_occurrences = totals["pages_completed"], totals["raw_occurrences"]
                attempt.new_jobs, attempt.changed_jobs = totals["new_jobs"], totals["changed_jobs"]; db.commit()
            totals["companies_completed"] = 1
            totals.update({key: getattr(adapter.metrics, key) for key in
                ("requests", "successes", "failures", "rate_limited", "timeouts")})
            logger.info("company crawl completed", extra={"crawl_run_id": run_id, "queue_item_id": item_id,
                "company_id": company_id, "ats_provider": provider, "tenant": tenant,
                "event": "company_completed", "metrics": dict(totals)})
            return totals, list(adapter.metrics.latency_ms)
        except RateLimited as exc: return self._fail(attempt_id, item_id, worker_id, "RATE_LIMITED", str(exc), 1, adapter.metrics)
        except RetryableAdapterError as exc: return self._fail(attempt_id, item_id, worker_id, "RETRYABLE_SOURCE_FAILURE", str(exc), 1, adapter.metrics)
        except (AdapterError, httpx.HTTPError) as exc: return self._fail(attempt_id, item_id, worker_id, "SOURCE_OR_PARSE_FAILURE", str(exc), 24, adapter.metrics)
        except Exception as exc:
            logger.exception("unexpected crawl failure", extra={"crawl_run_id": run_id, "queue_item_id": item_id,
                "ats_provider": provider, "tenant": tenant, "event": "company_failed"})
            return self._fail(attempt_id, item_id, worker_id, "INTERNAL_FAILURE", str(exc), 1, adapter.metrics)

    def _fail(self, attempt_id, item_id, worker_id, failure_class, message, retry_hours=24,
              metrics: AdapterMetrics | None = None):
        with self.session_factory() as db:
            item = db.get(models.CrawlQueueItem, item_id)
            if item and item.lease_owner == worker_id:
                item.status, item.last_result = "BLOCKED_RETRY", failure_class
                item.next_scan_after = datetime.now(timezone.utc) + timedelta(hours=retry_hours)
                item.lease_owner = item.lease_expires_at = None
            attempt = db.get(models.CrawlAttempt, attempt_id)
            if attempt:
                attempt.finished_at, attempt.status = datetime.now(timezone.utc), "FAILED"
                attempt.failure_class, attempt.error_message = failure_class, message[:2000]
            db.commit()
        logger.error("company crawl failed", extra={"queue_item_id": item_id,
            "failure_class": failure_class, "event": "company_failed"})
        totals = Counter(companies_failed=1, errors=1)
        if metrics is not None:
            totals.update({key: getattr(metrics, key) for key in
                ("requests", "successes", "failures", "rate_limited", "timeouts")})
        return totals, list(metrics.latency_ms) if metrics else []
