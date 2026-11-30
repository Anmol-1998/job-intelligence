import argparse
import json
import uuid

import pytest

from job_intelligence.crawler import cli


class _Session:
    def __init__(self, run): self.run = run
    def __enter__(self): return self
    def __exit__(self, *_): return None
    def get(self, *_): return self.run


class _Run:
    def __init__(self, status):
        self.status = status
        self.metrics_json = {"companies_attempted": 1}


def _args(tmp_path):
    return argparse.Namespace(recovery_minutes=30, timeout=20, concurrency=2, page_size=100,
        max_companies=1, verification_concurrency=2, verification_timeout=20, export_dir=tmp_path)


@pytest.mark.no_db
@pytest.mark.anyio
async def test_daily_run_verifies_and_exports_only_after_completed_crawl(monkeypatch, tmp_path, capsys):
    run_id = uuid.uuid4()
    run = _Run("COMPLETED")
    monkeypatch.setattr(cli, "SessionLocal", lambda: _Session(run))
    monkeypatch.setattr(cli, "recover_abandoned", lambda *_args, **_kwargs: {"runs": 0})

    class Runner:
        def __init__(self, *_args, **_kwargs): pass
        async def run(self, _maximum): return run_id

    monkeypatch.setattr(cli, "CrawlRunner", Runner)
    async def verify(*_args, **_kwargs): return {"jobs_attempted": 3, "statuses": {"PASS": 2, "FAIL": 1}}
    async def telegram(*_args, **_kwargs): return {"status": "SENT", "jobs": 2}
    async def email(*_args, **_kwargs): return {"status": "SKIPPED_DISABLED", "jobs": 0}
    monkeypatch.setattr(cli, "verify_run_id", verify)
    monkeypatch.setattr(cli, "export_scan_results", lambda *_args: 10)
    monkeypatch.setattr(cli, "export_verified_shortlist", lambda *_args: 2)
    monkeypatch.setattr(cli, "send_telegram_direct_apply_notifications", telegram)
    monkeypatch.setattr(cli, "send_direct_apply_notifications", email)

    await cli.daily_run(_args(tmp_path))
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "COMPLETED"
    assert result["verification"]["jobs_attempted"] == 3
    assert result["exports"]["scan_results"]["rows"] == 10
    assert result["exports"]["verified_shortlist"]["rows"] == 2
    assert result["notifications"]["telegram"]["status"] == "SENT"


@pytest.mark.no_db
@pytest.mark.anyio
async def test_daily_run_processes_positive_results_from_partial_crawl(monkeypatch, tmp_path, capsys):
    run_id = uuid.uuid4()
    monkeypatch.setattr(cli, "SessionLocal", lambda: _Session(_Run("PARTIAL")))
    monkeypatch.setattr(cli, "recover_abandoned", lambda *_args, **_kwargs: {})

    class Runner:
        def __init__(self, *_args, **_kwargs): pass
        async def run(self, _maximum): return run_id

    monkeypatch.setattr(cli, "CrawlRunner", Runner)
    async def verify(*_args, **_kwargs): return {"jobs_attempted": 4, "statuses": {"PASS": 3, "FAIL": 1}}
    async def telegram(*_args, **_kwargs): return {"status": "SENT", "jobs": 3}
    async def email(*_args, **_kwargs): return {"status": "SKIPPED_DISABLED", "jobs": 0}
    monkeypatch.setattr(cli, "verify_run_id", verify)
    monkeypatch.setattr(cli, "export_scan_results", lambda *_args: 12)
    monkeypatch.setattr(cli, "export_verified_shortlist", lambda *_args: 3)
    monkeypatch.setattr(cli, "send_telegram_direct_apply_notifications", telegram)
    monkeypatch.setattr(cli, "send_direct_apply_notifications", email)

    result = await cli.daily_run(_args(tmp_path))
    output = json.loads(capsys.readouterr().out)

    assert result["status"] == "PARTIAL"
    assert output["verification"]["jobs_attempted"] == 4
    assert output["exports"]["verified_shortlist"]["rows"] == 3
    assert output["notifications"]["telegram"]["status"] == "SENT"
    assert "failed boards were not used for closure reconciliation" in output["warning"]
