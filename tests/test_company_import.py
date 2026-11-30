from pathlib import Path

import pytest
from sqlalchemy import func, select

from job_intelligence import models
from job_intelligence.crawler.company_import import import_company_universe
from job_intelligence.db import SessionLocal


def test_company_universe_import_is_provenance_backed_and_idempotent(tmp_path: Path):
    source = tmp_path / "companies.csv"
    source.write_text(
        "company_key,company,ats_provider,ats_tenant,provenance_url,verification_method,verified_at_utc,canonical_careers_url,priority\n"
        "acme,Acme,greenhouse,acme,https://www.acme.example/careers,OFFICIAL_CAREERS_PAGE,2026-08-27T10:00:00Z,https://job-boards.greenhouse.io/acme,HIGH\n",
        encoding="utf-8",
    )
    with SessionLocal() as db:
        first = import_company_universe(db, source)
        second = import_company_universe(db, source)
        company = db.scalar(select(models.Company).where(models.Company.company_key == "acme"))
        queue = db.scalar(select(models.CrawlQueueItem).where(models.CrawlQueueItem.company_id == company.id))
        assert first == {"companies_created": 1, "queue_items_created": 1, "sources_created": 1, "rows": 1}
        assert second == {"companies_created": 0, "queue_items_created": 0, "sources_created": 0, "rows": 1}
        assert queue.ats_tenant == "acme" and queue.priority == 300


def test_company_universe_import_rolls_back_every_row_on_invalid_provenance(tmp_path: Path):
    source = tmp_path / "invalid.csv"
    source.write_text(
        "company_key,company,ats_provider,ats_tenant,provenance_url,verification_method,verified_at_utc\n"
        "valid,Valid,lever,valid,https://valid.example/careers,MANUAL_EXACT,2026-08-27T10:00:00+00:00\n"
        "invalid,Invalid,greenhouse,guessed,http://invalid.example,MANUAL_EXACT,2026-08-27T10:00:00+00:00\n",
        encoding="utf-8",
    )
    with SessionLocal() as db:
        with pytest.raises(ValueError, match="absolute HTTPS"):
            import_company_universe(db, source)
        assert db.scalar(select(func.count()).select_from(models.Company)) == 0
        assert db.scalar(select(func.count()).select_from(models.CompanyDiscoverySource)) == 0


def test_company_universe_rejects_one_tenant_assigned_to_two_companies(tmp_path: Path):
    source = tmp_path / "conflict.csv"
    source.write_text(
        "company_key,company,ats_provider,ats_tenant,provenance_url,verification_method,verified_at_utc\n"
        "one,One,greenhouse,shared,https://one.example/careers,MANUAL_EXACT,2026-08-27T10:00:00Z\n"
        "two,Two,greenhouse,shared,https://two.example/careers,MANUAL_EXACT,2026-08-27T10:00:00Z\n",
        encoding="utf-8",
    )
    with SessionLocal() as db:
        with pytest.raises(ValueError, match="already owned"):
            import_company_universe(db, source)
        assert db.scalar(select(func.count()).select_from(models.Company)) == 0
        assert db.scalar(select(func.count()).select_from(models.CrawlQueueItem)) == 0


def test_import_adopts_matching_legacy_company_without_key(tmp_path: Path):
    source = tmp_path / "legacy.csv"
    source.write_text(
        "company_key,company,ats_provider,ats_tenant,provenance_url,verification_method,verified_at_utc\n"
        "legacy,Legacy,greenhouse,legacy,https://legacy.example/careers,MANUAL_EXACT,2026-08-27T10:00:00Z\n",
        encoding="utf-8",
    )
    with SessionLocal() as db:
        company = models.Company(name="Legacy"); db.add(company); db.flush()
        db.add(models.CrawlQueueItem(company_id=company.id, ats_provider="greenhouse", ats_tenant="legacy",
            priority=100, status="PENDING", cursor_state={}))
        db.commit(); company_id = company.id
        result = import_company_universe(db, source)
        adopted = db.get(models.Company, company_id)
        assert result == {"companies_created": 0, "queue_items_created": 0, "sources_created": 1, "rows": 1}
        assert adopted.company_key == "legacy"
