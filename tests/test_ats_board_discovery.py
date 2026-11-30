import pytest
from datetime import datetime, timedelta, timezone

from job_intelligence.ats_board_discovery import extract_ats_board_reference
from job_intelligence.ats_directory_discovery import (
    _common_crawl_index_url,
    _due,
    _parse_common_crawl_rows,
    extract_board_slugs,
)


@pytest.mark.no_db
@pytest.mark.parametrize(("url", "provider", "tenant", "requisition"), [
    ("https://job-boards.greenhouse.io/acme/jobs/123?gh_jid=123", "greenhouse", "acme", "123"),
    ("https://jobs.lever.co/acme/req-7", "lever", "acme", "req-7"),
    ("https://jobs.ashbyhq.com/acme/req-8", "ashby", "acme", "req-8"),
    ("https://jobs.smartrecruiters.com/Acme/744000000009", "smartrecruiters", "Acme", "744000000009"),
    ("https://acme.wd5.myworkdayjobs.com/en-US/Acme/job/Backend-Engineer_R-12345", "workday",
     "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Acme/jobs|https://acme.wd5.myworkdayjobs.com/en-US/Acme",
     "R-12345"),
])
def test_extracts_supported_public_ats_identity(url, provider, tenant, requisition):
    reference = extract_ats_board_reference(url)
    assert reference is not None
    assert (reference.provider, reference.tenant, reference.requisition_id) == (provider, tenant, requisition)


@pytest.mark.no_db
@pytest.mark.parametrize("url", [
    "https://remoteok.com/remote-jobs/7",
    "https://example.com/jobs/acme/7",
    "http://jobs.lever.co/acme/req-7",
])
def test_ignores_non_official_or_unsupported_urls(url):
    assert extract_ats_board_reference(url) is None


@pytest.mark.no_db
@pytest.mark.parametrize(("provider", "urls", "expected"), [
    ("greenhouse", [
        "https://job-boards.greenhouse.io/acme/jobs/1",
        "https://boards.greenhouse.io/Acme/jobs/2",
        "https://example.com/acme/jobs/3",
        "https://job-boards.greenhouse.io/embed/jobs/4",
    ], ["acme"]),
    ("lever", [
        "https://jobs.lever.co/acme/1",
        "https://jobs.lever.co/other/2",
        "https://jobs.lever.co/jobs/3",
        "https://evil.example/acme/4",
    ], ["acme", "other"]),
    ("ashby", ["https://jobs.ashbyhq.com/acme/1", "https://jobs.ashbyhq.com/acme"], ["acme"]),
    ("smartrecruiters", [
        "https://jobs.smartrecruiters.com/Acme/744000000001",
        "https://jobs.smartrecruiters.com/Acme",
        "https://example.com/Acme/2",
    ], ["Acme"]),
    ("workday", [
        "https://acme.wd5.myworkdayjobs.com/en-US/Acme/job/Backend_R-1",
        "https://acme.wd5.myworkdayjobs.com/en-US/Acme",
    ], [
        "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Acme/jobs|https://acme.wd5.myworkdayjobs.com/en-US/Acme"
    ]),
])
def test_directory_extraction_only_accepts_exact_ats_hosts(provider, urls, expected):
    assert extract_board_slugs(provider, urls) == expected


@pytest.mark.no_db
def test_directory_due_after_hour_and_not_while_running():
    now = datetime(2026, 8, 31, 12, 0, tzinfo=timezone.utc)
    assert _due(None, now)
    assert not _due(type("Run", (), {"status": "RUNNING", "finished_at": None})(), now)
    completed = type("Run", (), {"status": "COMPLETED", "finished_at": now - timedelta(hours=1)})()
    assert _due(completed, now)
    recent = type("Run", (), {"status": "COMPLETED", "finished_at": now - timedelta(minutes=59)})()
    assert not _due(recent, now)


@pytest.mark.no_db
def test_common_crawl_directory_parsers_accept_documented_json_lines():
    payload = [{"id": "CC-MAIN-2026-08", "name": "unused"}]
    assert _common_crawl_index_url(payload) == "https://index.commoncrawl.org/CC-MAIN-2026-08-index"
    body = '\n'.join([
        '{"url":"https://jobs.lever.co/acme/1","status":"200"}',
        "not-json",
        '{"url":"https://jobs.lever.co/other/2","status":"200"}',
    ])
    assert _parse_common_crawl_rows(body) == [
        "https://jobs.lever.co/acme/1", "https://jobs.lever.co/other/2"
    ]
