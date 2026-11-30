import pytest
import json
from pathlib import Path

from job_intelligence.crawler.triage import is_target_tech_role, triage

pytestmark = pytest.mark.no_db


def test_remote_alone_fails_closed():
    assert triage("Backend Engineer", "Remote").result_code == "INDIA_UNVERIFIED"


def test_india_backend_is_plausible_but_not_verified_recommendation():
    result = triage("Software Engineer II, Backend", "Pune, India")
    assert result.plausible
    assert "exact verification" in result.reason


def test_specialist_role_without_engineering_archetype_is_not_plausible():
    assert triage("Senior Implementation Specialist", "Bengaluru, India").result_code == "TITLE_NOT_PLAUSIBLE"


def test_frontend_heavy_software_engineer_is_excluded():
    assert triage("Software Engineer II - Frontend", "Bengaluru, India").result_code == "TITLE_EXCLUDED"


@pytest.mark.parametrize("title", [
    "Backend Developer",
    "Platform Engineer",
    "Site Reliability Engineer",
    "DevOps / Cloud Engineer",
    "Data Engineer",
    "Product Engineer",
    "QA Automation Engineer",
    "Security Engineer",
    "Mobile Developer - Android",
    "Software Engineering Manager",
    "Technical Support Engineer",
])
def test_broad_technical_board_gate_accepts_related_titles(title):
    assert is_target_tech_role(title)


@pytest.mark.parametrize("title", [
    "Recruiter",
    "Account Executive",
    "Sales Engineer",
    "Field Engineer",
    "Mechanical Engineer",
    "Customer Success Manager",
    "Finance Manager",
    "Teacher",
])
def test_broad_technical_board_gate_rejects_unrelated_titles(title):
    assert not is_target_tech_role(title)


@pytest.mark.parametrize("fixture", json.loads(
    (Path(__file__).parent / "fixtures" / "triage_regressions.json").read_text(encoding="utf-8")),
    ids=lambda fixture: fixture["case"],
)
def test_named_triage_regressions(fixture):
    assert triage(fixture["title"], fixture["location"]).result_code == fixture["expected_result"]
