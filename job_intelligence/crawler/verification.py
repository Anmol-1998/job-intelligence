import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from job_intelligence import models
from job_intelligence.crawler.adapters.base import HostRateLimiter
from job_intelligence.crawler.triage import triage
from job_intelligence.security import validate_public_https_url
from job_intelligence.identity import job_identity, workday_host
from job_intelligence.assessment import assess, plain_text


GENERIC_PATHS = ("", "/", "/careers", "/jobs", "/search")


def plausible_job_ids_for_run(db: Session, crawl_run_id: uuid.UUID) -> list[uuid.UUID]:
    latest = (select(func.max(models.VerificationAttempt.verified_at)).where(
        models.VerificationAttempt.job_id == models.Job.id).correlate(models.Job).scalar_subquery())
    records = db.execute(select(models.RawJobObservation, models.Job, models.Company, latest.label("last_verified"))
        .join(models.Job, models.Job.id == models.RawJobObservation.job_id)
        .join(models.Company, models.Company.id == models.Job.company_id)
        .where(models.RawJobObservation.crawl_run_id == crawl_run_id)
        .order_by(latest.asc().nullsfirst(), models.Job.posted_at.desc().nullslast(), models.Job.first_seen_at.desc())).all()
    seen, selected, employers = set(), [], {}
    cutoff = datetime.now(timezone.utc) - timedelta(hours=24)
    for obs, job, company, verified in records:
        key = job_identity(obs.ats_provider, obs.source_url, obs.external_requisition_id, company.company_key or str(company.id))
        if key in seen or (verified and verified > cutoff) or not triage(obs.title_raw, obs.location_raw).plausible: continue
        seen.add(key)
        if employers.get(key[0], 0) >= 3: continue
        selected.append(job.id); employers[key[0]] = employers.get(key[0], 0) + 1
        if len(selected) >= 20: break
    return selected


def workday_detail_url(url):
    host = workday_host(url)
    parts = urlsplit(url).path.split("/")
    if not host or len(parts) < 5 or parts[3] != "job": raise ValueError("Invalid Workday exact URL")
    return f"https://{host}/wday/cxs/{host.split('.')[0]}/{parts[2]}/" + "/".join(parts[3:])


def source_date(value):
    if not isinstance(value, str): return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if len(value) == 10: parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed if parsed.tzinfo is not None else None
    except ValueError: return None


async def verify_exact_job(db: Session, client: httpx.AsyncClient, job_id: uuid.UUID,
                           limiter: HostRateLimiter | None = None,
                           crawl_run_id: uuid.UUID | None = None) -> models.VerificationAttempt:
    job = db.get(models.Job, job_id)
    if job is None: raise LookupError("job not found")
    now = datetime.now(timezone.utc)
    description = ""
    try:
        validate_public_https_url(job.canonical_url)
        structured_workday = job.ats_provider == "workday" and workday_host(job.canonical_url)
        target = workday_detail_url(job.canonical_url) if structured_workday else job.canonical_url
        if limiter: await limiter.wait(target)
        response = await client.get(target, follow_redirects=False)
        resolved = job.canonical_url
        if response.status_code in (404, 410):
            job.current_application_available = False
            result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="FAIL",
                http_status=response.status_code, resolved_url=resolved, exact_requisition_present=False,
                application_available=False, india_eligibility=job.india_eligibility,
                failure_class="EXPLICIT_TERMINAL", evidence={})
        elif 300 <= response.status_code < 400:
            target = response.headers.get("location", "")
            path = urlsplit(target).path.rstrip("/").casefold()
            failure = "REDIRECT_TO_GENERIC_CAREERS" if path in GENERIC_PATHS else "REDIRECT_UNVERIFIED"
            result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="TECHNICALLY_UNVERIFIABLE",
                http_status=response.status_code, resolved_url=target, exact_requisition_present=False,
                application_available=False, india_eligibility=job.india_eligibility, failure_class=failure, evidence={})
        elif response.status_code == 200 and structured_workday:
            info = response.json().get("jobPostingInfo", {})
            if not isinstance(info, dict): raise ValueError("Invalid Workday job detail")
            exact = str(info.get("jobReqId", "")) == job.external_requisition_id
            title_present = " ".join(str(info.get("title", "")).casefold().split()) == " ".join(job.title.casefold().split())
            available = info.get("canApply") is True
            description = plain_text(str(info.get("jobDescription") or ""))
            posted = source_date(info.get("startDate") or info.get("datePosted"))
            if posted: job.posted_at = posted
            # API locations are more precise than listing strings such as '2 Locations'.
            locations = [str(info.get("location") or ""), *[str(x) for x in info.get("additionalLocations", []) or []]]
            from job_intelligence.crawler.ingestion import india_eligibility
            eligibility, country, mode = india_eligibility("; ".join(locations))
            if eligibility in ("VERIFIED_INDIA", "VERIFIED_INDIA_REMOTE"):
                job.location_text, job.india_eligibility, job.country_code, job.work_mode = "; ".join(locations), eligibility, country, mode
            passed = exact and title_present and available and job.india_eligibility in ("VERIFIED_INDIA", "VERIFIED_INDIA_REMOTE")
            if exact: job.current_application_available = available
            result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="PASS" if passed else "FAIL",
                http_status=200, resolved_url=resolved, exact_requisition_present=exact, application_available=available,
                india_eligibility=job.india_eligibility, failure_class=None if passed else "EXACT_REQUISITION_GATE_FAILED",
                evidence={"title_present": title_present, "detail_source": target, "posted_at_source": info.get("startDate") or info.get("datePosted")})
        elif response.status_code == 200:
            description = plain_text(response.text)
            body = response.text.casefold()
            req_present = bool(job.external_requisition_id and job.external_requisition_id.casefold() in body)
            title_present = job.title.casefold() in body
            application_present = any(marker in body for marker in ("apply", "application", "submit application"))
            javascript_shell = not req_present and not title_present and any(
                marker in body for marker in ("enable javascript", 'id="root"', "id='root'", 'id="app"', "id='app'")
            )
            if javascript_shell:
                result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="TECHNICALLY_UNVERIFIABLE",
                    http_status=200, resolved_url=resolved, exact_requisition_present=False,
                    application_available=False, india_eligibility=job.india_eligibility,
                    failure_class="JAVASCRIPT_REQUIRED", evidence={"title_present": False})
            else:
                job.current_application_available = application_present
                passed = req_present and title_present and application_present and job.india_eligibility in ("VERIFIED_INDIA", "VERIFIED_INDIA_REMOTE")
                result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="PASS" if passed else "FAIL",
                    http_status=200, resolved_url=resolved, exact_requisition_present=req_present,
                    application_available=application_present, india_eligibility=job.india_eligibility,
                    failure_class=None if passed else "EXACT_REQUISITION_GATE_FAILED",
                    evidence={"title_present": title_present})
        else:
            result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="TECHNICALLY_UNVERIFIABLE",
                http_status=response.status_code, resolved_url=resolved, exact_requisition_present=False,
                application_available=False, india_eligibility=job.india_eligibility,
                failure_class="HTTP_UNVERIFIABLE", evidence={})
    except ValueError:
        result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="TECHNICALLY_UNVERIFIABLE",
            http_status=None, resolved_url=None, exact_requisition_present=False, application_available=False,
            india_eligibility=job.india_eligibility, failure_class="OUTBOUND_URL_PROHIBITED", evidence={})
    except (httpx.TimeoutException, httpx.TransportError) as exc:
        result = models.VerificationAttempt(job_id=job.id, verified_at=now, status="TECHNICALLY_UNVERIFIABLE",
            http_status=None, resolved_url=None, exact_requisition_present=False, application_available=False,
            india_eligibility=job.india_eligibility, failure_class=type(exc).__name__.upper(), evidence={})
    if result.status == "PASS":
        job.current_status = "OPEN"
    elif result.failure_class == "EXPLICIT_TERMINAL":
        job.current_status = "CLOSED"
    result.crawl_run_id = crawl_run_id
    if description:
        result.evidence = {**(result.evidence or {}), "description_text": description[:100000],
            "assessment": assess(job.title, job.location_text, description, posted_at=job.posted_at, now=now)}
    db.add(result); db.commit(); return result
