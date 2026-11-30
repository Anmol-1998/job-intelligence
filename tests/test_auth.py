from datetime import datetime, timezone

from fastapi.testclient import TestClient

from job_intelligence import models
from job_intelligence.db import SessionLocal
from job_intelligence.main import app
from job_intelligence.security import SESSION_COOKIE, _decode_session, hash_password


def _create_user(email: str, role: str = "USER", must_change: bool = False) -> models.User:
    with SessionLocal() as db:
        user = models.User(email=email, display_name=email.split("@")[0].title(), role=role,
            password_hash=hash_password("correct-password"), is_active=True,
            must_change_password=must_change)
        db.add(user); db.commit(); return user


def _login(browser: TestClient, email: str) -> None:
    browser.get("/login")
    response = browser.post("/login", data={"email": email, "password": "correct-password",
        "csrf_token": browser.cookies.get("job_intelligence_login_csrf")},
        follow_redirects=False)
    assert response.status_code == 303
    browser.headers["X-CSRF-Token"] = _decode_session(browser.cookies.get(SESSION_COOKIE))["csrf"]


def test_normal_user_cannot_access_admin_operations():
    _create_user("person@example.test")
    with TestClient(app) as browser:
        _login(browser, "person@example.test")
        for path in ("/ui/runs", "/ui/queue", "/ui/companies", "/ui/admin/users"):
            assert browser.get(path).status_code == 403
        assert browser.get("/ui/jobs").status_code == 200


def test_user_cannot_read_another_users_application(client):
    other = _create_user("other@example.test")
    with SessionLocal() as db:
        company = models.Company(name="Isolation Co", company_key="isolation-co"); db.add(company); db.flush()
        job = models.Job(company_id=company.id, canonical_url="https://example.test/isolation", title="Backend Engineer",
            first_seen_at=datetime.now(timezone.utc), last_seen_at=datetime.now(timezone.utc))
        db.add(job); db.flush()
        application = models.Application(user_id=other.id, job_id=job.id, applied_at=datetime.now(timezone.utc),
            application_method="DIRECT", status="APPLIED")
        db.add(application); db.commit(); application_id = application.id
    assert client.get(f"/ui/applications/{application_id}").status_code == 404
    assert client.post(f"/ui/applications/{application_id}/status", data={"status": "INTERVIEW"}).status_code == 404


def test_authenticated_mutation_rejects_missing_csrf(client):
    token = client.headers.pop("X-CSRF-Token")
    try: assert client.post("/ui/resumes", data={"name": "A", "target": "B"}).status_code == 403
    finally: client.headers["X-CSRF-Token"] = token


def test_temporary_password_requires_change():
    _create_user("new@example.test", must_change=True)
    with TestClient(app) as browser:
        _login(browser, "new@example.test")
        assert browser.get("/ui", follow_redirects=False).headers["location"] == "/ui/account/password"
        response = browser.post("/ui/account/password", data={"current_password": "correct-password",
            "new_password": "new-secure-password", "confirm_password": "new-secure-password"},
            follow_redirects=False)
        assert response.status_code == 303
        assert browser.get("/ui").status_code == 200
