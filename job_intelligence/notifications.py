"""Mobile and email notifications for verified direct-application jobs."""

import asyncio
import json
import smtplib
from datetime import datetime, timezone
from email.message import EmailMessage
from html import escape
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from sqlalchemy import exists, select
from sqlalchemy.orm import aliased

from job_intelligence import models
from job_intelligence.config import get_settings
from job_intelligence.crawler.triage import is_target_tech_role
from job_intelligence.db import SessionLocal
from job_intelligence.identity import job_identity
from job_intelligence.recommendations import select_recommendations


EMAIL_NOTIFICATION_TYPE = "DIRECT_APPLY_EMAIL"
TELEGRAM_NOTIFICATION_TYPE = "DIRECT_APPLY_TELEGRAM"
TELEGRAM_CHAT_INTERVAL_SECONDS = 1.05
TELEGRAM_RATE_LIMIT_RETRIES = 3


def build_direct_apply_email(jobs: list[dict[str, str]], now: datetime | None = None) -> EmailMessage:
    """Build a compact email containing official direct-application links."""
    now = now or datetime.now(timezone.utc)
    message = EmailMessage()
    message["Subject"] = f"{len(jobs)} verified tech jobs ready for direct application"
    lines = [
        "Verified technical roles with a live official application page.",
        f"Generated: {now.astimezone().strftime('%Y-%m-%d %H:%M %Z')}",
        "",
    ]
    for index, job in enumerate(jobs, start=1):
        lines.extend([
            f"{index}. {job['title']} — {job['company']}",
            f"   Location: {job['location'] or 'Not stated'}",
            f"   Direct application: {job['url']}",
            f"   ATS: {job['ats_provider']} | Requisition: {job['requisition_id']}",
            "",
        ])
    message.set_content("\n".join(lines))
    return message


def _send_smtp(message: EmailMessage, *, host: str, port: int,
               username: str, password: str, sender: str) -> None:
    message["From"] = sender
    with smtplib.SMTP(host, port, timeout=30) as smtp:
        smtp.ehlo()
        smtp.starttls()
        smtp.ehlo()
        smtp.login(username, password)
        smtp.send_message(message)


def build_telegram_message(job: dict[str, str], chat_id: str) -> dict[str, Any]:
    """Build one Telegram message with an official direct-apply button."""
    text = "\n".join([
        f"<b>{escape(job['title'])}</b>",
        escape(job["company"]),
        f"📍 {escape(job['location'] or 'Location not stated')}",
        escape(job.get("reason", "Review full job requirements before applying")),
        f"Posting freshness: {escape(job.get('freshness', 'UNKNOWN'))}",
        f"ATS: {escape(job['ats_provider'])} · Req: {escape(job['requisition_id'])}",
    ])
    return {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "reply_markup": {"inline_keyboard": [[{
            "text": "Apply on official site",
            "url": job["url"],
        }]]},
    }


def _telegram_request(token: str, method: str, payload: dict[str, Any]) -> dict[str, Any]:
    # urllib does not emit the token-bearing Bot API URL to the application
    # HTTP logger. Never include the token or full URL in raised errors.
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Telegram API rejected request")
    return result


def _telegram_retry_after(error: HTTPError) -> float | None:
    """Return Telegram's requested 429 cooldown without exposing request data."""
    if error.code != 429:
        return None
    try:
        payload = json.loads(error.read().decode("utf-8"))
        seconds = float(payload.get("parameters", {}).get("retry_after", 1))
    except (AttributeError, TypeError, ValueError, json.JSONDecodeError, UnicodeDecodeError):
        seconds = 1
    return max(1, seconds)


def _eligible_jobs(db, recipient: str, notification_type: str,
                   *, maximum: int | None = None) -> list[dict[str, Any]]:
    delivered = db.execute(select(models.Job, models.Company).join(models.Company,
        models.Company.id == models.Job.company_id).join(models.JobEmailNotification,
        models.JobEmailNotification.job_id == models.Job.id).where(
        models.JobEmailNotification.recipient == recipient,
        models.JobEmailNotification.notification_type == notification_type,
        models.JobEmailNotification.status == "SENT"))
    excluded = {job_identity(job.ats_provider, job.canonical_url,
        job.external_requisition_id or job.canonical_url, company.company_key or str(company.id))
        for job, company in delivered}
    items = select_recommendations(db, excluded_keys=excluded, maximum=min(maximum or 8, 8))
    return [{"job_id": item["job"].id, "title": item["job"].title,
        "company": item["company_name"], "location": item["job"].location_text or "",
        "url": item["job"].canonical_url, "ats_provider": item["job"].ats_provider,
        "requisition_id": item["job"].external_requisition_id,
        "reason": item["assessment"]["reason"], "freshness": item["assessment"]["freshness"]} for item in items]


def _record_delivery(db, jobs: list[dict[str, Any]], recipient: str, notification_type: str,
                     *, status: str, now: datetime, error: str | None = None) -> None:
    for job in jobs:
        record = db.scalar(select(models.JobEmailNotification).where(
            models.JobEmailNotification.job_id == job["job_id"],
            models.JobEmailNotification.recipient == recipient,
            models.JobEmailNotification.notification_type == notification_type,
        ))
        if record is None:
            record = models.JobEmailNotification(
                job_id=job["job_id"], recipient=recipient,
                notification_type=notification_type, status=status,
                attempts=1, sent_at=now if status == "SENT" else None,
                last_error=error,
            )
            db.add(record)
        else:
            record.status = status
            record.attempts += 1
            record.sent_at = now if status == "SENT" else record.sent_at
            record.last_error = error
    db.commit()


async def send_direct_apply_notifications(crawl_run_id: Any | None = None) -> dict[str, Any]:
    """Email unsent, recently observed, exact-verified direct-apply jobs.

    ``crawl_run_id`` is retained in the API for run-summary callers and future
    audit metadata; eligibility is based on the current open job plus its
    latest exact verification so a still-live job is not missed when a prior
    email attempt failed.
    """
    del crawl_run_id
    settings = get_settings()
    recipient = settings.email_to.strip().casefold()
    sender = (settings.email_from or settings.smtp_username).strip()
    if not settings.email_enabled:
        return {"status": "SKIPPED_DISABLED", "recipient": recipient, "jobs": 0}
    if not recipient or not settings.smtp_username or not settings.smtp_password or not sender:
        return {
            "status": "SKIPPED_NOT_CONFIGURED",
            "recipient": recipient,
            "jobs": 0,
            "missing": [name for name, value in (
                ("email_to", recipient), ("smtp_username", settings.smtp_username),
                ("smtp_password", settings.smtp_password), ("email_from_or_smtp_username", sender),
            ) if not value],
        }

    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        jobs = _eligible_jobs(db, recipient, EMAIL_NOTIFICATION_TYPE)
    if not jobs:
        return {"status": "NO_NEW_JOBS", "recipient": recipient, "jobs": 0}

    message = build_direct_apply_email(jobs, now)
    try:
        await asyncio.to_thread(_send_smtp, message, host=settings.smtp_host,
            port=settings.smtp_port, username=settings.smtp_username,
            password=settings.smtp_password, sender=sender)
    except (OSError, smtplib.SMTPException) as exc:
        with SessionLocal() as db:
            _record_delivery(db, jobs, recipient, EMAIL_NOTIFICATION_TYPE,
                status="FAILED", now=now, error=type(exc).__name__)
        return {"status": "FAILED", "recipient": recipient, "jobs": len(jobs),
            "failure_class": type(exc).__name__}

    with SessionLocal() as db:
        _record_delivery(db, jobs, recipient, EMAIL_NOTIFICATION_TYPE, status="SENT", now=now)
    return {"status": "SENT", "recipient": recipient, "jobs": len(jobs)}


async def send_telegram_direct_apply_notifications(crawl_run_id: Any | None = None) -> dict[str, Any]:
    """Push unsent exact-verified jobs to the configured private chat."""
    del crawl_run_id
    settings = get_settings()
    chat_id = settings.telegram_chat_id.strip()
    token = settings.telegram_bot_token.strip()
    if not settings.telegram_enabled:
        return {"status": "SKIPPED_DISABLED", "jobs": 0}
    if not token or not chat_id:
        return {"status": "SKIPPED_NOT_CONFIGURED", "jobs": 0,
            "missing": [name for name, value in (
                ("telegram_bot_token", token), ("telegram_chat_id", chat_id)
            ) if not value]}

    recipient = f"telegram:{chat_id}"
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        jobs = _eligible_jobs(db, recipient, TELEGRAM_NOTIFICATION_TYPE)
    if not jobs:
        return {"status": "NO_NEW_JOBS", "jobs": 0}

    sent = 0
    failed = 0
    failure_classes: dict[str, int] = {}
    for index, job in enumerate(jobs):
        failure: str | None = None
        for retry_number in range(TELEGRAM_RATE_LIMIT_RETRIES + 1):
            try:
                await asyncio.to_thread(_telegram_request, token, "sendMessage",
                    build_telegram_message(job, chat_id))
                failure = None
                break
            except HTTPError as exc:
                retry_after = _telegram_retry_after(exc)
                if retry_after is not None and retry_number < TELEGRAM_RATE_LIMIT_RETRIES:
                    await asyncio.sleep(retry_after)
                    continue
                failure = type(exc).__name__
                break
            except (URLError, OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
                failure = type(exc).__name__
                break
        if failure is not None:
            failed += 1
            failure_classes[failure] = failure_classes.get(failure, 0) + 1
            with SessionLocal() as db:
                _record_delivery(db, [job], recipient, TELEGRAM_NOTIFICATION_TYPE,
                    status="FAILED", now=now, error=failure)
            continue
        sent += 1
        with SessionLocal() as db:
            _record_delivery(db, [job], recipient, TELEGRAM_NOTIFICATION_TYPE,
                status="SENT", now=now)
        if index < len(jobs) - 1:
            await asyncio.sleep(TELEGRAM_CHAT_INTERVAL_SECONDS)
    status = "SENT" if not failed else ("FAILED" if not sent else "PARTIAL")
    return {"status": status, "jobs": len(jobs), "sent": sent, "failed": failed,
        "failure_classes": failure_classes}


async def list_telegram_chats() -> dict[str, Any]:
    """List chats that have messaged the configured bot, without exposing its token."""
    token = get_settings().telegram_bot_token.strip()
    if not token:
        return {"status": "SKIPPED_NOT_CONFIGURED", "missing": ["telegram_bot_token"], "chats": []}
    try:
        payload = await asyncio.to_thread(_telegram_request, token, "getUpdates",
            {"limit": 100, "allowed_updates": ["message"]})
    except (HTTPError, URLError, OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        return {"status": "FAILED", "failure_class": type(exc).__name__, "chats": []}
    chats: dict[str, dict[str, Any]] = {}
    for update in payload.get("result", []):
        if not isinstance(update, dict) or not isinstance(update.get("message"), dict):
            continue
        chat = update["message"].get("chat")
        if not isinstance(chat, dict) or chat.get("id") is None:
            continue
        chat_id = str(chat["id"])
        display_name = " ".join(str(chat.get(key) or "").strip()
            for key in ("first_name", "last_name") if chat.get(key)).strip()
        chats[chat_id] = {"chat_id": chat_id, "type": str(chat.get("type") or ""),
            "username": str(chat.get("username") or ""), "display_name": display_name}
    return {"status": "OK", "chats": list(chats.values())}


async def send_telegram_test() -> dict[str, Any]:
    """Send a harmless setup confirmation to the configured private chat."""
    settings = get_settings()
    token = settings.telegram_bot_token.strip()
    chat_id = settings.telegram_chat_id.strip()
    if not token or not chat_id:
        return {"status": "SKIPPED_NOT_CONFIGURED", "missing": [name for name, value in (
            ("telegram_bot_token", token), ("telegram_chat_id", chat_id)
        ) if not value]}
    try:
        await asyncio.to_thread(_telegram_request, token, "sendMessage", {
            "chat_id": chat_id,
            "text": "Job Intelligence mobile notifications are configured successfully.",
        })
    except (HTTPError, URLError, OSError, RuntimeError, ValueError, json.JSONDecodeError) as exc:
        return {"status": "FAILED", "failure_class": type(exc).__name__}
    return {"status": "SENT"}
