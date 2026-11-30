import json
import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree

import httpx
from sqlalchemy.orm import Session

from job_intelligence import models
from job_intelligence.discovery import ingest_leads
from job_intelligence.security import validate_public_https_url

MAX_DOCUMENT_BYTES = 2_000_000
JOB_PATH = re.compile(r"(?:job|career|opening|position|vacanc)", re.I)


class _JsonLdParser(HTMLParser):
    def __init__(self):
        super().__init__(); self.in_json = False; self.parts = []; self.documents = []
    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag.casefold() == "script" and values.get("type", "").casefold() == "application/ld+json":
            self.in_json = True; self.parts = []
    def handle_data(self, data):
        if self.in_json: self.parts.append(data)
    def handle_endtag(self, tag):
        if tag.casefold() == "script" and self.in_json:
            try: self.documents.append(json.loads("".join(self.parts)))
            except (ValueError, TypeError): pass
            self.in_json = False; self.parts = []


def extract_jobposting_leads(html: str, page_url: str, company_name: str) -> list[dict]:
    parser = _JsonLdParser(); parser.feed(html)
    leads = []
    def visit(value):
        if isinstance(value, list):
            for item in value: visit(item)
        elif isinstance(value, dict):
            kinds = value.get("@type", [])
            if isinstance(kinds, str): kinds = [kinds]
            if "JobPosting" in kinds:
                url = value.get("url") or value.get("sameAs") or page_url
                leads.append({"url": urljoin(page_url, str(url)), "title": str(value.get("title") or ""),
                    "company": company_name})
            for key in ("@graph", "itemListElement"): visit(value.get(key))
    for document in parser.documents: visit(document)
    return leads


def extract_sitemap_urls(xml: bytes) -> tuple[list[str], list[str]]:
    if b"<!DOCTYPE" in xml.upper() or b"<!ENTITY" in xml.upper():
        raise ValueError("DTD and entity declarations are prohibited")
    root = ElementTree.fromstring(xml)
    locations = [node.text.strip() for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "loc" and node.text]
    if root.tag.rsplit("}", 1)[-1] == "sitemapindex": return [], locations
    return [url for url in locations if JOB_PATH.search(urlsplit(url).path)], []


async def _bounded_get(client: httpx.AsyncClient, url: str) -> httpx.Response:
    validate_public_https_url(url)
    response = await client.get(url, follow_redirects=False)
    response.raise_for_status()
    if len(response.content) > MAX_DOCUMENT_BYTES: raise ValueError("Source document exceeds 2 MB limit")
    return response


async def discover_company_site(db: Session, client: httpx.AsyncClient, company: models.Company) -> dict:
    if not company.careers_url: raise ValueError("company has no careers URL")
    careers_url = validate_public_https_url(company.careers_url)
    scan = models.ScanRun(started_at=datetime.now(timezone.utc), source="LOCAL_SCANNER",
        scan_version="discovery-company-site-1", status="RUNNING",
        metadata_json={"lead_source": "COMPANY_SITE", "company_id": str(company.id), "company": company.name})
    db.add(scan); db.commit()
    try:
        origin = f"{urlsplit(careers_url).scheme}://{urlsplit(careers_url).netloc}"
        robots_url = origin + "/robots.txt"; sitemap_urls = []
        robots_response = await client.get(robots_url, follow_redirects=False)
        robots = RobotFileParser(); robots.set_url(robots_url)
        if robots_response.status_code == 200:
            if len(robots_response.content) > MAX_DOCUMENT_BYTES: raise ValueError("robots.txt exceeds 2 MB limit")
            robots.parse(robots_response.text.splitlines())
            sitemap_urls = [line.split(":", 1)[1].strip() for line in robots_response.text.splitlines()
                if line.casefold().startswith("sitemap:")][:3]
            if not robots.can_fetch("AnmolCareerCrawler", careers_url): raise PermissionError("ROBOTS_DISALLOWED")
        page = await _bounded_get(client, careers_url)
        leads = extract_jobposting_leads(page.text, careers_url, company.name)
        if not sitemap_urls: sitemap_urls = [origin + "/sitemap.xml"]
        pending = sitemap_urls[:3]
        for _ in range(3):
            if not pending: break
            sitemap_url = pending.pop(0)
            try:
                sitemap = await _bounded_get(client, sitemap_url)
                job_urls, nested = extract_sitemap_urls(sitemap.content)
                leads.extend({"url": url, "title": "", "company": company.name} for url in job_urls[:500])
                pending.extend(nested[:3 - len(pending)])
            except (httpx.HTTPError, ValueError, ElementTree.ParseError):
                continue
        return ingest_leads(db, leads, "COMPANY_SITE", scan=scan)
    except Exception as exc:
        scan.status, scan.finished_at = "FAILED", datetime.now(timezone.utc)
        scan.error_message = type(exc).__name__ if not isinstance(exc, PermissionError) else str(exc)
        db.commit(); raise
