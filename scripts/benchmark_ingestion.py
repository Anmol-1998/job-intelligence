#!/usr/bin/env python3
import argparse
import time
from datetime import datetime, timezone

from job_intelligence import models
from job_intelligence.crawler.ingestion import ingest_page
from job_intelligence.crawler.types import RawJob
from job_intelligence.db import SessionLocal


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--observations", type=int, default=10_000)
    parser.add_argument("--batch-size", type=int, default=250)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        transaction = db.begin()
        company = models.Company(name="Synthetic load benchmark")
        run = models.CrawlRun(started_at=now, status="RUNNING", metrics_json={})
        db.add_all([company, run]); db.flush()
        started = time.perf_counter()
        for offset in range(0, args.observations, args.batch_size):
            jobs = tuple(RawJob("greenhouse", str(i), f"https://benchmark.invalid/jobs/{i}",
                f"https://benchmark.invalid/jobs/{i}", "Software Engineer II, Backend", "Pune, India",
                "APIs PostgreSQL reliability", now, now, {"id": i})
                for i in range(offset, min(offset + args.batch_size, args.observations)))
            ingest_page(db, crawl_run_id=run.id, company_id=company.id, raw_jobs=jobs, observed_at=now, commit=False)
        elapsed = time.perf_counter() - started
        transaction.rollback()
    print({"observations": args.observations, "batch_size": args.batch_size,
           "elapsed_seconds": round(elapsed, 3), "observations_per_second": round(args.observations / elapsed, 1)})


if __name__ == "__main__": main()
