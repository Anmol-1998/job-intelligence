import pytest

from job_intelligence.security import validate_public_https_url


@pytest.mark.no_db
@pytest.mark.parametrize("url", [
    "http://jobs.example/1", "https://localhost/jobs/1", "https://127.0.0.1/jobs/1",
    "https://10.0.0.4/jobs/1", "https://169.254.169.254/latest/meta-data",
    "https://user:pass@jobs.example/1", "https://jobs.example:8443/1",
])
def test_outbound_url_policy_rejects_unsafe_targets(url):
    with pytest.raises(ValueError): validate_public_https_url(url)


@pytest.mark.no_db
def test_outbound_url_policy_accepts_public_https_hostname():
    assert validate_public_https_url("https://jobs.example.com/requisitions/123") == "https://jobs.example.com/requisitions/123"
