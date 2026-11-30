import httpx
import pytest

from job_intelligence.discovery import discover_google
from job_intelligence import models
from job_intelligence.db import SessionLocal
from sqlalchemy import select


@pytest.mark.no_db
@pytest.mark.anyio
async def test_google_discovery_requires_credentials_before_network_access():
    called = False
    def transport(_request):
        nonlocal called; called = True
        return httpx.Response(200, json={"items": []})
    async with httpx.AsyncClient(transport=httpx.MockTransport(transport)) as client:
        with pytest.raises(RuntimeError, match="credentials are not configured"):
            await discover_google(None, client, api_key="", engine_id="", queries=["backend jobs India"])
    assert called is False


@pytest.mark.no_db
@pytest.mark.anyio
async def test_google_discovery_rejects_unbounded_query_batches():
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(500))) as client:
        with pytest.raises(ValueError, match="between 1 and 20"):
            await discover_google(None, client, api_key="secret", engine_id="engine", queries=["q"] * 21)


@pytest.mark.anyio
async def test_google_source_failure_is_persisted_without_leaking_key():
    async with httpx.AsyncClient(transport=httpx.MockTransport(
            lambda _request: httpx.Response(503, request=_request))) as client:
        with SessionLocal() as db:
            with pytest.raises(httpx.HTTPStatusError):
                await discover_google(db, client, api_key="do-not-log", engine_id="engine",
                    queries=["backend engineer India"])
    with SessionLocal() as db:
        run = db.scalar(select(models.ScanRun).where(models.ScanRun.scan_version == "discovery-google-1"))
        assert run.status == "FAILED" and run.finished_at is not None
        assert "503" in run.error_message and "do-not-log" not in run.error_message
