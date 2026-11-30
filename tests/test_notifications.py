from io import BytesIO
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

from job_intelligence.notifications import (_eligible_jobs, _telegram_retry_after,
    build_direct_apply_email, build_telegram_message)


pytestmark = pytest.mark.no_db


def test_direct_apply_email_contains_official_application_details():
    message = build_direct_apply_email([{
        "title": "Backend Developer",
        "company": "Example Tech",
        "location": "Remote",
        "url": "https://jobs.example.test/backend-1",
        "ats_provider": "greenhouse",
        "requisition_id": "backend-1",
    }])
    body = message.get_content()
    assert message["Subject"] == "1 verified tech jobs ready for direct application"
    assert "Backend Developer — Example Tech" in body
    assert "https://jobs.example.test/backend-1" in body


def test_telegram_message_has_escaped_text_and_direct_apply_button():
    payload = build_telegram_message({
        "title": "Backend <Developer>",
        "company": "Example & Tech",
        "location": "Remote",
        "url": "https://jobs.example.test/backend-1",
        "ats_provider": "greenhouse",
        "requisition_id": "backend-1",
    }, "12345")
    assert payload["chat_id"] == "12345"
    assert "Backend &lt;Developer&gt;" in payload["text"]
    assert "Example &amp; Tech" in payload["text"]
    assert payload["reply_markup"]["inline_keyboard"][0][0]["url"] == "https://jobs.example.test/backend-1"


def test_telegram_selection_does_not_truncate_before_tech_filtering():
    non_tech_rows = [(
        SimpleNamespace(id=index, title="Account Manager", location_text="Remote",
            canonical_url=f"https://jobs.example.test/{index}", ats_provider="greenhouse",
            external_requisition_id=str(index)),
        SimpleNamespace(name="Example"),
        SimpleNamespace(resolved_url=f"https://jobs.example.test/{index}"),
    ) for index in range(120)]
    eligible_rows = [(
        SimpleNamespace(id=999 + index, title="Backend Software Engineer", location_text="Mumbai",
            canonical_url=f"https://jobs.example.test/backend-{index}", ats_provider="greenhouse",
            external_requisition_id=f"backend-{index}"),
        SimpleNamespace(name="Target Tech"),
        SimpleNamespace(resolved_url=f"https://jobs.example.test/backend-{index}"),
    ) for index in range(25)]

    class FakeDb:
        def execute(self, statement):
            assert "LIMIT" not in str(statement).upper()
            return iter([*non_tech_rows, *eligible_rows])

    jobs = _eligible_jobs(FakeDb(), "telegram:123", "DIRECT_APPLY_TELEGRAM")

    assert len(jobs) == 25
    assert {job["title"] for job in jobs} == {"Backend Software Engineer"}


def test_telegram_rate_limit_uses_server_retry_after():
    error = HTTPError("https://api.telegram.invalid", 429, "Too Many Requests", {},
        BytesIO(b'{"ok":false,"parameters":{"retry_after":7}}'))

    assert _telegram_retry_after(error) == 7
