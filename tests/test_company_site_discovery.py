import pytest

from job_intelligence.company_site_discovery import extract_jobposting_leads, extract_sitemap_urls


@pytest.mark.no_db
def test_extracts_nested_jobposting_json_ld_with_official_url():
    html = '''<script type="application/ld+json">{"@graph":[{"@type":"Organization","name":"Acme"},{"@type":"JobPosting","title":"Backend Engineer II","url":"/jobs/REQ-7"}]}</script>'''
    assert extract_jobposting_leads(html, "https://acme.example/careers", "Acme") == [{
        "url": "https://acme.example/jobs/REQ-7", "title": "Backend Engineer II", "company": "Acme"}]


@pytest.mark.no_db
def test_malformed_json_ld_is_ignored_not_promoted():
    assert extract_jobposting_leads('<script type="application/ld+json">{bad</script>',
        "https://acme.example/careers", "Acme") == []


@pytest.mark.no_db
def test_sitemap_filters_non_job_urls_and_recognizes_index():
    urls, nested = extract_sitemap_urls(b'''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>https://acme.example/about</loc></url><url><loc>https://acme.example/careers/backend-7</loc></url></urlset>''')
    assert urls == ["https://acme.example/careers/backend-7"] and nested == []
    urls, nested = extract_sitemap_urls(b'''<sitemapindex><sitemap><loc>https://acme.example/jobs-sitemap.xml</loc></sitemap></sitemapindex>''')
    assert urls == [] and nested == ["https://acme.example/jobs-sitemap.xml"]
