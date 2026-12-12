# tests/test_source_reliability.py
import json
import pytest
import responses
from types import SimpleNamespace

from connectors.base import SourceError, http_json
from connectors.w1_ats_src import SoftgardenConnector, TeamtailorConnector
from models import SourceHealth
from worker import _record_source
from models import Profile, User


class TestHttpJson:
    def test_returns_json_on_200(self):
        with responses.RequestsMock() as rsps:
            rsps.add(responses.GET, "https://example.test/api", json={"jobs": [1]}, status=200)
            assert http_json("https://example.test/api", source="tsrc") == {"jobs": [1]}

    def test_raises_source_error_with_status_on_non_200(self):
        with responses.RequestsMock() as rsps:
            rsps.add(responses.GET, "https://example.test/api", body="Forbidden", status=403)
            with pytest.raises(SourceError) as ei:
                http_json("https://example.test/api", source="tsrc")
        assert ei.value.status_code == 403
        assert "HTTP 403" in str(ei.value)
        assert ei.value.url == "https://example.test/api"

    def test_raises_source_error_on_non_json_body(self):
        with responses.RequestsMock() as rsps:
            rsps.add(responses.GET, "https://example.test/api", body="<html>boom</html>", status=200)
            with pytest.raises(SourceError) as ei:
                http_json("https://example.test/api", source="tsrc")
        assert "non-JSON" in str(ei.value)
        assert ei.value.status_code == 200

def _stub_profile(kws=None):
    return SimpleNamespace(kw_list=kws or ["python"], role_list=None)


class TestTeamtailorRetrofit:
    def test_ok_listing_parses_to_normalized_job(self):
        with responses.RequestsMock() as rsps:
            rsps.add(
                responses.GET,
                "https://api.teamtailor.com/v1/jobs",
                json={"data": [{
                    "id": "10", "attributes": {"title": "Python Dev", "company-name": "Acme",
                                               "location": "Berlin, Germany", "remote": True,
                                               "description": "<p>hello</p>",
                                               "created-at": "2026-08-01T00:00:00Z"},
                }]},
                status=200,
            )
            jobs = TeamtailorConnector().fetch(_stub_profile())
        assert len(jobs) == 1
        assert jobs[0].title == "Python Dev"
        assert jobs[0].country_code == "DE"

    def test_500_raises_source_error_with_status(self):
        with responses.RequestsMock() as rsps:
            rsps.add(responses.GET, "https://api.teamtailor.com/v1/jobs", body="boom", status=500)
            with pytest.raises(SourceError) as ei:
                TeamtailorConnector().fetch(_stub_profile())
        assert ei.value.status_code == 500
        assert "HTTP 500" in str(ei.value)


class TestSoftgardenRetrofit:
    def test_404_raises_source_error(self):
        with responses.RequestsMock() as rsps:
            rsps.add(responses.GET, "https://www.softgarden.de/api/v1/jobs", body="gone", status=404)
            with pytest.raises(SourceError) as ei:
                SoftgardenConnector().fetch(_stub_profile())
        assert ei.value.status_code == 404


class TestSourceHealthEvidence:
    def test_records_status_code_and_latency_on_error(self, session):
        _record_source(session, "teamtailor", "error",
                       error="HTTP 500", status_code=500, latency_ms=1234)
        session.commit()
        sh = session.get(SourceHealth, "teamtailor")
        assert sh.http_status == 500
        assert sh.latency_ms == 1234
        assert sh.consecutive_failures == 1

    def test_records_latency_on_ok_and_resets_failures(self, session):
        _record_source(session, "teamtailor", "ok", count=5, latency_ms=321)
        session.commit()
        sh = session.get(SourceHealth, "teamtailor")
        assert sh.http_status is None
        assert sh.latency_ms == 321
        assert sh.consecutive_failures == 0


class TestRegistryComposition:
    def test_parked_and_dead_sources_absent_from_get_connectors(self, session):
        u = User(telegram_id="999", name="Reg")
        session.add(u)
        session.flush()
        p = Profile(user_id=u.id, remote_ok=True, countries=json.dumps(["ID"]))
        session.add(p)
        session.commit()

        from connectors.registry import get_connectors
        names = {c.name for c in get_connectors(p)}

        assert not {"pinpoint", "homerun", "gohire", "breezyhr", "dice", "findwork"} & names
        assert {"teamtailor", "softgarden", "jobgether"} <= names


from connectors.remote_src import HackerNewsConnector


class TestHackerNews:
    def test_emits_thread_job_even_when_keywords_absent_from_story_text(self, monkeypatch):
        conn = HackerNewsConnector()
        monkeypatch.setattr(conn, "_find_hiring_threads", lambda: [{
            "objectID": "41728594",
            "title": "Ask HN: Who is hiring? (August 2026)",
            "story_text": None,
        }])
        jobs = conn.fetch(SimpleNamespace(
            kw_list=["rust"], role_list=None, remote_ok=True))
        assert len(jobs) == 1
        assert jobs[0].url == "https://news.ycombinator.com/item?id=41728594"
        assert jobs[0].source == "hackernews"

    def test_rotting_sources_excludes_hackernews_and_ats(self, session):
        for src in ("remotive", "hackernews", "greenhouse"):
            for _ in range(6):
                _record_source(session, src, "ok", count=0)
        session.commit()
        from worker import _rotting_sources
        assert _rotting_sources(session, min_runs=3) == ["remotive"]


from connectors.w1_open_src import JobgetherConnector

FEED_XML = """<?xml version="1.0"?>
<rss version="2.0"><channel><title>t</title><item>
<title>Ruby Engineer</title><link>https://jobgether.com/offer/1</link>
<description>Remote role</description><pubDate>Thu, 01 Aug 2026 00:00:00 GMT</pubDate>
</item></channel></rss>"""


class TestJobgether:
    @responses.activate
    def test_fetch_sends_browser_like_headers_and_parses_feed(self):
        responses.add(responses.GET, "https://jobgether.com/feed/",
                      body=FEED_XML, status=200)
        jobs = JobgetherConnector().fetch(_stub_profile(["ruby"]))
        req = responses.calls[0].request
        assert req.headers.get("Referer") == "https://jobgether.com/"
        assert req.headers.get("Upgrade-Insecure-Requests") == "1"
        assert len(jobs) == 1
        assert jobs[0].title == "Ruby Engineer"
