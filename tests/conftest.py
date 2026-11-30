import os

os.environ.setdefault("JOB_INTELLIGENCE_API_TOKEN", "integration-test-token")
os.environ.setdefault("JOB_INTELLIGENCE_DATABASE_URL", "postgresql+psycopg://job_intelligence:test-local-only@127.0.0.1:54330/job_intelligence_test")
os.environ.setdefault("JOB_INTELLIGENCE_UI_SESSION_SECRET", "integration-test-session-secret-with-32-characters")

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from job_intelligence.db import engine
from job_intelligence.main import app
from job_intelligence import models
from job_intelligence.security import _decode_session, hash_password, SESSION_COOKIE


@pytest.fixture(autouse=True)
def clean_database(request):
    if request.node.get_closest_marker("no_db"):
        yield
        return
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE operation_jobs, security_audit_events, users, job_reviews, resume_versions, verification_attempts, discovery_source_occurrences, candidate_source_occurrences, crawl_attempts, job_state_events, raw_job_observations, crawl_queue, crawl_runs, application_events, applications, scan_job_results, job_snapshots, discovered_candidates, scan_runs, jobs, company_discovery_sources, companies RESTART IDENTITY CASCADE"))
    yield
    with engine.begin() as connection:
        connection.execute(text("TRUNCATE operation_jobs, security_audit_events, users, job_reviews, resume_versions, verification_attempts, discovery_source_occurrences, candidate_source_occurrences, crawl_attempts, job_state_events, raw_job_observations, crawl_queue, crawl_runs, application_events, applications, scan_job_results, job_snapshots, discovered_candidates, scan_runs, jobs, company_discovery_sources, companies RESTART IDENTITY CASCADE"))


@pytest.fixture
def client():
    with TestClient(app, headers={"Authorization": "Bearer integration-test-token"}) as value:
        from job_intelligence.db import SessionLocal
        with SessionLocal() as db:
            db.add(models.User(email="admin@example.test", display_name="Test Admin", role="ADMIN",
                password_hash=hash_password("integration-password"), is_active=True, must_change_password=False)); db.commit()
        value.get("/login")
        response = value.post("/login", data={"email": "admin@example.test", "password": "integration-password",
            "csrf_token": value.cookies.get("job_intelligence_login_csrf")})
        assert response.status_code == 200
        session = _decode_session(value.cookies.get(SESSION_COOKIE))
        value.headers["X-CSRF-Token"] = session["csrf"]
        yield value
