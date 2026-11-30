import httpx
import pytest

from job_intelligence.public_feeds import (
    PUBLIC_FEEDS,
    parse_arbeitnow,
    parse_himalayas,
    parse_jobicy,
    parse_remote_ok,
    parse_rss_feed,
)


def response(body, *, json_body=False):
    return httpx.Response(200, json=body) if json_body else httpx.Response(200, content=body.encode())


@pytest.mark.no_db
def test_rss_parser_supports_atom_links_and_creator():
    value = response('''<feed xmlns="http://www.w3.org/2005/Atom">
      <entry><title>Backend Engineer</title><link href="https://example.test/jobs/1"/>
      <author><name>Example Co</name></author></entry></feed>''')
    assert parse_rss_feed(value) == [{
        "url": "https://example.test/jobs/1", "title": "Backend Engineer", "company": "Example Co"}]


@pytest.mark.no_db
def test_rss_parser_extracts_direct_external_application_link():
    value = response('''<rss><channel><item>
      <title>Backend Engineer</title><link>https://jobs.example.test/1</link>
      <description><![CDATA[<a href="https://jobs.lever.co/acme/req-1">Apply</a>]]></description>
      <author>Example Co</author></item></channel></rss>''')
    assert parse_rss_feed(value) == [{
        "url": "https://jobs.lever.co/acme/req-1",
        "source_url": "https://jobs.example.test/1",
        "title": "Backend Engineer",
        "company": "Example Co",
    }]


@pytest.mark.no_db
def test_remote_ok_parser_ignores_legal_preamble():
    value = response([
        {"legal": "terms"},
        {"id": 7, "url": "https://remoteok.com/remote-jobs/7", "position": "Senior Backend Engineer", "company": "Acme"},
    ], json_body=True)
    assert parse_remote_ok(value) == [{
        "url": "https://remoteok.com/remote-jobs/7", "title": "Senior Backend Engineer", "company": "Acme"}]


@pytest.mark.no_db
def test_remote_ok_parser_preserves_feed_url_when_apply_url_is_available():
    value = response([{
        "url": "https://remoteok.com/remote-jobs/7",
        "apply_url": "https://jobs.lever.co/acme/req-7",
        "position": "Senior Backend Engineer",
        "company": "Acme",
    }], json_body=True)
    assert parse_remote_ok(value) == [{
        "url": "https://jobs.lever.co/acme/req-7",
        "source_url": "https://remoteok.com/remote-jobs/7",
        "title": "Senior Backend Engineer",
        "company": "Acme",
    }]


@pytest.mark.no_db
@pytest.mark.parametrize(("parser", "payload", "expected"), [
    (parse_himalayas, {"jobs": [{"url": "https://himalayas.app/jobs/1", "title": "Platform Engineer", "companyName": "Acme"}]},
     {"url": "https://himalayas.app/jobs/1", "title": "Platform Engineer", "company": "Acme"}),
    (parse_jobicy, {"jobs": [{"url": "https://jobicy.com/jobs/1", "jobTitle": "Go Backend Engineer", "companyName": "Acme"}]},
     {"url": "https://jobicy.com/jobs/1", "title": "Go Backend Engineer", "company": "Acme"}),
    (parse_arbeitnow, {"data": [{"url": "https://arbeitnow.com/jobs/1", "title": "Software Engineer", "company_name": "Acme"}]},
     {"url": "https://arbeitnow.com/jobs/1", "title": "Software Engineer", "company": "Acme"}),
])
def test_json_feed_parsers(parser, payload, expected):
    assert parser(response(payload, json_body=True)) == [expected]


@pytest.mark.no_db
def test_public_feed_inventory_includes_broad_programming_categories():
    keys = {feed.key for feed in PUBLIC_FEEDS}
    assert "we-work-remotely-all" in keys
    assert "we-work-remotely-full-stack" in keys
    assert "remotive-software-development" in keys
    assert "remotive-devops" in keys
