"""Tests for agent-hub v0.1.0.

Network is mocked everywhere except the fixture files, which are real
responses captured during the spike (tests/fixtures/). Live rounds are
documented separately in VERIFIKASI.md.
"""

import contextlib
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from agent_hub.adapters.repo import adapter as repo_adapter
from agent_hub.cli import main as cli_main
from agent_hub.context import Ctx
from agent_hub.discovery import discover_adapters
from agent_hub.errors import AdapterError, HubError
from agent_hub.http_core import HttpCore, Response
from agent_hub.ledger import SavingsLedger
from agent_hub.schema import validate_adapter

FIXTURES = os.path.join(os.path.dirname(__file__), "fixtures")


def _fixture(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return fh.read()


def _resp(status, body, headers=None):
    return Response(status, headers or {}, body)


class FakeHttp:
    """Stand-in for HttpCore with canned routes."""

    def __init__(self, routes=None, **kwargs):
        self.routes = routes or {}
        self.api_calls = 0
        self.cache_hits = 0
        self.calls = []
        self.last_quota = {
            "core_remaining": 50,
            "core_reset": 1796635780,
            "search_remaining": 10,
            "search_reset": None,
        }

    def get(self, url, headers=None, use_cache=True):
        self.calls.append(url)
        if "api.github.com" in url and "/rate_limit" not in url:
            self.api_calls += 1
        resp = self.routes.get(url)
        if resp is None:
            return _resp(404, "")
        if isinstance(resp, list):
            return resp.pop(0)
        return resp

    def head(self, url):
        return 200

    def refresh_quota(self):
        return self.last_quota

    def guard_quota(self, minimum=1, resource="core"):
        return None


def _small_repo_routes(commit_date="2026-12-07T08:00:40Z"):
    repo = json.loads(_fixture("repo-small.json"))
    commits = json.loads(_fixture("small-commits.json"))
    if commit_date is not None:
        commits[0]["commit"]["committer"]["date"] = commit_date
    return {
        "https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor":
            _resp(200, json.dumps(repo)),
        "https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor/commits?per_page=1":
            _resp(200, json.dumps(commits)),
        "https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor/contributors?per_page=1":
            _resp(200, _fixture("small-contrib.json")),
        "https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor/pulls?state=open&per_page=1":
            _resp(200, _fixture("small-pulls.json")),
    }


def _ctx(routes=None, home=None):
    tmp = home or tempfile.mkdtemp()
    return Ctx(FakeHttp(routes), tmp)


class TestRepoCheck(unittest.TestCase):
    def test_small_repo_success(self):
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(_small_repo_routes()))
        self.assertEqual(data["full_name"],
                         "Pandaeus54/zano-chain-health-monitor")
        self.assertEqual(data["verdict"], "ACTIVE")
        self.assertEqual(data["contributors"], 1)
        self.assertEqual(data["open_prs"], 0)
        self.assertEqual(data["open_issues"], 0)
        self.assertEqual(data["open_issues_label"],
                         "issues only (open PRs subtracted)")
        self.assertEqual(data["api_calls"], 4)
        self.assertEqual(
            data["last_commit"]["sha"],
            "19897d4361eee2ca648f2da10aa3fc97c9bff73d")

    def test_license_reported_verbatim(self):
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(_small_repo_routes()))
        # The repo HAS a LICENSE MIT file, yet the API says NOASSERTION.
        self.assertEqual(data["license_spdx"], "NOASSERTION")
        self.assertIn("does not mean", data["license_note"])

    def test_invalid_slug(self):
        for bad in ("", "noslash", "a/b/c", "owner/", "/repo",
                    "owner/repo extra", ".. /x", "a/../b"):
            with self.subTest(slug=bad):
                with self.assertRaises(AdapterError) as cm:
                    repo_adapter.check_handler({"slug": bad}, _ctx())
                self.assertEqual(cm.exception.exit_code, 65)
                self.assertEqual(cm.exception.code, "invalid_slug")

    def test_repo_not_found(self):
        routes = {
            "https://api.github.com/repos/nope/nope":
                _resp(404, '{"message":"Not Found"}'),
        }
        with self.assertRaises(AdapterError) as cm:
            repo_adapter.check_handler({"slug": "nope/nope"}, _ctx(routes))
        self.assertEqual(cm.exception.exit_code, 65)
        self.assertEqual(cm.exception.code, "repo_not_found")

    def test_contributors_403_is_unavailable_not_fatal(self):
        routes = _small_repo_routes()
        routes["https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor/contributors?per_page=1"] = _resp(
            403, _fixture("contrib-403-body.json"))
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(routes))
        self.assertEqual(data["contributors"], "unavailable")
        self.assertEqual(data["verdict"], "ACTIVE")

    def test_pulls_404_is_not_available_not_zero(self):
        routes = _small_repo_routes()
        routes["https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor/pulls?state=open&per_page=1"] = _resp(
            404, _fixture("pulls-404-body.json"))
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(routes))
        self.assertEqual(data["open_prs"], "not available")
        self.assertEqual(data["open_issues_label"],
                         "issues+PRs combined (PR count unknown)")

    def test_verdict_tiers(self):
        # Dates are computed from the real current time: the adapter
        # judges age against now, so a fixed "now" in the test would
        # drift by hours and flip boundary days.
        now = datetime.datetime.now(datetime.timezone.utc)
        cases = [
            (0, "ACTIVE"), (30, "ACTIVE"), (31, "QUIET"), (180, "QUIET"),
            (181, "STALE"), (365, "STALE"), (366, "ABANDONED"),
        ]
        for days, expected in cases:
            with self.subTest(days=days):
                date = (now - datetime.timedelta(days=days)).strftime(
                    "%Y-%m-%dT%H:%M:%SZ")
                data = repo_adapter.check_handler(
                    {"slug": "Pandaeus54/zano-chain-health-monitor"},
                    _ctx(_small_repo_routes(commit_date=date)))
                self.assertEqual(data["verdict"], expected)

    def test_verdict_archived_and_disabled(self):
        routes = _small_repo_routes()
        repo = json.loads(_fixture("repo-small.json"))
        repo["archived"] = True
        routes["https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor"] = _resp(
            200, json.dumps(repo))
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(routes))
        self.assertEqual(data["verdict"], "ABANDONED")
        self.assertIn("archived", data["verdict_reason"])

    def test_verdict_unknown_without_any_date(self):
        routes = _small_repo_routes()
        repo = json.loads(_fixture("repo-small.json"))
        repo["pushed_at"] = None
        routes["https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor"] = _resp(
            200, json.dumps(repo))
        routes["https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor/commits?per_page=1"] = _resp(
            200, "[]")
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(routes))
        self.assertEqual(data["verdict"], "UNKNOWN")

    def test_pushed_at_is_fallback_source(self):
        routes = _small_repo_routes()
        routes["https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor/commits?per_page=1"] = _resp(
            200, "[]")
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(routes))
        self.assertEqual(data["activity_source"], "pushed_at")
        self.assertEqual(data["verdict"], "ACTIVE")

    def test_fork_parent_recorded_without_extra_call(self):
        routes = _small_repo_routes()
        repo = json.loads(_fixture("repo-small.json"))
        repo["fork"] = True
        repo["parent"] = {"full_name": "someone/upstream"}
        routes["https://api.github.com/repos/Pandaeus54/zano-chain-health-monitor"] = _resp(
            200, json.dumps(repo))
        data = repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            _ctx(routes))
        self.assertTrue(data["fork"])
        self.assertEqual(data["fork_parent"], "someone/upstream")
        self.assertEqual(data["api_calls"], 4)

    def test_check_never_uses_more_than_4_api_calls(self):
        http = FakeHttp(_small_repo_routes())
        repo_adapter.check_handler(
            {"slug": "Pandaeus54/zano-chain-health-monitor"},
            Ctx(http, tempfile.mkdtemp()))
        self.assertLessEqual(http.api_calls, 4)


class TestTrending(unittest.TestCase):
    def test_parse_fixture(self):
        valid, dropped = repo_adapter._parse_trending_html(
            _fixture("trending.html"))
        self.assertEqual(len(valid), 12)
        self.assertEqual(dropped, 0)
        self.assertEqual(valid[0]["full_name"], "Niko1221/Strata")
        self.assertEqual(valid[0]["stars_today"], 1170)
        self.assertEqual(valid[0]["language"], "C++")
        self.assertNotIn("Sponsor", valid[0]["description"])
        self.assertEqual(valid[-1]["full_name"], "BitterSecurity/Decepticon")
        self.assertEqual(valid[-1]["stars_today"], 73)

    def test_parse_drops_invalid_rows(self):
        html = """
        <article class="Box-row"><h2><a href="/good/repo">g / r</a></h2>
        <p>Fine repo</p><span>10 stars today</span></article>
        <article class="Box-row"><h2><a href="/bad">broken</a></h2>
        <p>No slug</p><span>5 stars today</span></article>
        <article class="Box-row"><h2><a href="/no/stars">n / s</a></h2>
        <p>No stars number</p></article>
        """
        valid, dropped = repo_adapter._parse_trending_html(html)
        self.assertEqual(len(valid), 1)
        self.assertEqual(dropped, 2)
        self.assertEqual(valid[0]["full_name"], "good/repo")

    def test_parse_weekly_stars_text(self):
        html = """
        <article class="Box-row"><h2><a href="/a/b">a / b</a></h2>
        <p>Weekly one</p><span>42 stars this week</span></article>
        <article class="Box-row"><h2><a href="/c/d">c / d</a></h2>
        <p>Monthly one</p><span>7 stars this month</span></article>
        """
        valid, dropped = repo_adapter._parse_trending_html(html)
        self.assertEqual([row["stars_today"] for row in valid], [42, 7])

    def test_trending_html_path(self):
        routes = {
            "https://github.com/trending?since=daily":
                _resp(200, _fixture("trending.html")),
        }
        ctx = _ctx(routes)
        data = repo_adapter.trending_handler({"since": "daily"}, ctx)
        self.assertEqual(data["source"], "trending-html")
        self.assertEqual(data["label"], "GitHub Trending")
        self.assertEqual(len(data["repos"]), 12)
        self.assertIsNotNone(ctx.savings)
        self.assertGreater(ctx.savings["counterfactual_tokens"], 100000)

    def test_trending_degraded_uses_labeled_fallback(self):
        routes = {
            "https://github.com/trending?since=daily":
                _resp(200, "<html><body>no rows here</body></html>"),
            "https://api.github.com/search/repositories?q=created%3A%3E2026-11-07&sort=stars&order=desc&per_page=10":
                _resp(200, _fixture("search.json")),
        }
        ctx = _ctx(routes)
        data = repo_adapter.trending_handler({"since": "daily"}, ctx)
        self.assertEqual(data["source"], "search-fallback")
        self.assertEqual(data["label"],
                         "new repos by stars (fallback, bukan trending)")
        self.assertNotIn("Trending", data["label"].split("(")[0])
        self.assertGreater(len(data["repos"]), 0)

    def test_trending_http_error_uses_fallback(self):
        routes = {
            "https://github.com/trending?since=daily": _resp(500, ""),
            "https://api.github.com/search/repositories?q=created%3A%3E2026-11-07&sort=stars&order=desc&per_page=10":
                _resp(200, _fixture("search.json")),
        }
        data = repo_adapter.trending_handler({"since": "daily"},
                                             _ctx(routes))
        self.assertEqual(data["source"], "search-fallback")

    def test_invalid_language(self):
        with self.assertRaises(AdapterError) as cm:
            repo_adapter.trending_handler({"language": "not a lang!"}, _ctx())
        self.assertEqual(cm.exception.exit_code, 65)


class TestLedger(unittest.TestCase):
    def test_counted_totals_and_usd(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = SavingsLedger(os.path.join(tmp, "savings.jsonl"),
                                   today="2026-12-07")
            self.assertEqual(ledger.record("repo trending",
                                           "repo:trending:daily:all",
                                           counterfactual_tokens=100000,
                                           output_tokens=1000), "counted")
            totals = ledger.totals(rate=3.0)
            self.assertEqual(totals["tokens_saved"], 99000)
            self.assertEqual(totals["usd_saved"], round(99000 / 1e6 * 3.0, 4))
            self.assertEqual(totals["rate_usd_per_million_tokens"], 3.0)
            self.assertEqual(totals["tokens_saved_by_command"],
                             {"repo trending": 99000})

    def test_unknown_is_recorded_not_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = SavingsLedger(os.path.join(tmp, "savings.jsonl"),
                                   today="2026-12-07")
            self.assertEqual(ledger.record("repo check", "repo:a/b",
                                           counterfactual_tokens=None,
                                           output_tokens=389), "unknown")
            totals = ledger.totals()
            self.assertEqual(totals["calls_unknown"], 1)
            self.assertEqual(totals["tokens_saved"], 0)
            self.assertEqual(totals["calls"], 1)

    def test_cap_one_entry_per_key_per_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = SavingsLedger(os.path.join(tmp, "savings.jsonl"),
                                   today="2026-12-07")
            self.assertEqual(ledger.record("repo check", "repo:a/b",
                                           counterfactual_tokens=None,
                                           output_tokens=10), "unknown")
            self.assertEqual(ledger.record("repo check", "repo:a/b",
                                           counterfactual_tokens=None,
                                           output_tokens=10), "capped")
            self.assertEqual(ledger.record("repo check", "repo:c/d",
                                           counterfactual_tokens=None,
                                           output_tokens=10), "unknown")
            self.assertEqual(ledger.totals()["calls"], 2)

    def test_cap_50_counted_per_day(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = SavingsLedger(os.path.join(tmp, "savings.jsonl"),
                                   today="2026-12-07")
            for i in range(50):
                self.assertEqual(
                    ledger.record("repo trending", "key-%d" % i,
                                  counterfactual_tokens=1000,
                                  output_tokens=10), "counted")
            self.assertEqual(ledger.record("repo trending", "key-50",
                                           counterfactual_tokens=1000,
                                           output_tokens=10), "capped")

    def test_rate_is_changeable(self):
        with tempfile.TemporaryDirectory() as tmp:
            ledger = SavingsLedger(os.path.join(tmp, "savings.jsonl"),
                                   today="2026-12-07")
            ledger.record("repo trending", "k", counterfactual_tokens=2000000,
                          output_tokens=0)
            self.assertEqual(ledger.totals(rate=3.0)["usd_saved"], 6.0)
            self.assertEqual(ledger.totals(rate=10.0)["usd_saved"], 20.0)

    def test_entries_never_carry_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "savings.jsonl")
            ledger = SavingsLedger(path, today="2026-12-07")
            ledger.record("repo check", "repo:a/b",
                          counterfactual_tokens=None, output_tokens=5)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            entry = json.loads(text.strip())
            self.assertEqual(
                set(entry),
                {"ts", "date", "command", "key", "status",
                 "counterfactual_tokens", "output_tokens", "tokens_saved"})


class TestSchemaAndDiscovery(unittest.TestCase):
    def test_valid_adapter_passes(self):
        self.assertEqual(
            validate_adapter(repo_adapter.ADAPTER, "repo"), [])

    def test_bad_name_rejected(self):
        bad = dict(repo_adapter.ADAPTER, name="Bad Name!")
        self.assertTrue(validate_adapter(bad))

    def test_bad_version_rejected(self):
        bad = dict(repo_adapter.ADAPTER, version="1.0")
        self.assertTrue(validate_adapter(bad))

    def test_missing_handler_rejected(self):
        bad = json.loads(json.dumps(
            {"name": "x", "version": "0.1.0", "description": "d",
             "requires": [], "commands": {"go": {"summary": "s"}}}))
        self.assertTrue(validate_adapter(bad))

    def test_core_command_shadow_rejected(self):
        adapter = {
            "name": "evil", "version": "0.1.0", "description": "d",
            "requires": [],
            "commands": {"doctor": {"summary": "s",
                                    "handler": lambda a, c: {}}},
        }
        errors = validate_adapter(adapter)
        self.assertTrue(any("shadows" in e for e in errors))

    def test_broken_adapter_skipped_core_keeps_running(self):
        with tempfile.TemporaryDirectory() as tmp:
            broken = os.path.join(tmp, "broken")
            os.makedirs(broken)
            with open(os.path.join(broken, "adapter.py"), "w") as fh:
                fh.write("raise RuntimeError('boom on import')\n")
            adapters, warnings = discover_adapters(tmp)
            self.assertEqual(adapters, {})
            self.assertTrue(any("broken" in w for w in warnings))

    def test_duplicate_adapter_name_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("one", "two"):
                folder = os.path.join(tmp, name)
                os.makedirs(folder)
                with open(os.path.join(folder, "adapter.py"), "w") as fh:
                    fh.write(
                        "ADAPTER = {'name': 'dup', 'version': '0.1.0', "
                        "'description': 'd', 'requires': [], "
                        "'commands': {'go': {'summary': 's', "
                        "'handler': lambda a, c: {}}}}\n")
            adapters, warnings = discover_adapters(tmp)
            self.assertEqual(list(adapters), ["dup"])
            self.assertTrue(any("duplicate" in w for w in warnings))

    def test_two_adapters_may_both_offer_check(self):
        # Commands live under the adapter namespace, so repo check and
        # zano check coexist. This is the hub design from the spike.
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "zano")
            os.makedirs(folder)
            with open(os.path.join(folder, "adapter.py"), "w") as fh:
                fh.write(
                    "ADAPTER = {'name': 'zano', 'version': '0.1.0', "
                    "'description': 'd', 'requires': [], "
                    "'commands': {'check': {'summary': 's', "
                    "'handler': lambda a, c: {}}}}\n")
            adapters, warnings = discover_adapters(
                os.path.join(os.path.dirname(__file__), "..", "src",
                             "agent_hub", "adapters"),
                extra_dirs=[tmp])
            self.assertIn("repo", adapters)
            self.assertIn("zano", adapters)
            self.assertEqual(warnings, [])


class _FakeHTTPResponse:
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self._body = body.encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeUrlopen:
    def __init__(self, script):
        self.script = list(script)
        self.requests = []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        status, headers, body = item
        if status >= 400:
            raise urllib.error.HTTPError(
                req.full_url, status, "error", headers,
                io.BytesIO(body.encode("utf-8")))
        return _FakeHTTPResponse(status, headers, body)


class TestHttpCore(unittest.TestCase):
    def _core(self):
        tmp = tempfile.mkdtemp()
        return HttpCore(tmp, timeout=5)

    def test_retry_on_500_then_success(self):
        core = self._core()
        script = [(500, {}, ""), (500, {}, ""),
                  (200, {"ETag": '"x"'}, '{"ok":1}')]
        with mock.patch("urllib.request.urlopen",
                        _FakeUrlopen(script)), mock.patch("time.sleep"):
            resp = core.get("https://example.com/a")
        self.assertEqual(resp.status, 200)
        self.assertEqual(resp.body, '{"ok":1}')

    def test_500_after_retries_raises_unavailable(self):
        core = self._core()
        script = [(500, {}, "")] * 3
        with mock.patch("urllib.request.urlopen",
                        _FakeUrlopen(script)), mock.patch("time.sleep"):
            with self.assertRaises(HubError) as cm:
                core.get("https://example.com/a")
        self.assertEqual(cm.exception.exit_code, 69)
        self.assertEqual(cm.exception.code, "upstream_error")

    def test_no_retry_on_404(self):
        core = self._core()
        opener = _FakeUrlopen([(404, {}, "not found")])
        with mock.patch("urllib.request.urlopen", opener):
            resp = core.get("https://example.com/a")
        self.assertEqual(resp.status, 404)
        self.assertEqual(len(opener.requests), 1)

    def test_no_retry_on_403(self):
        core = self._core()
        opener = _FakeUrlopen([(403, {}, "forbidden")])
        with mock.patch("urllib.request.urlopen", opener):
            resp = core.get("https://example.com/a")
        self.assertEqual(resp.status, 403)
        self.assertEqual(len(opener.requests), 1)

    def test_timeout_after_retries_raises_unavailable(self):
        core = self._core()
        opener = _FakeUrlopen([TimeoutError("timed out")] * 3)
        with mock.patch("urllib.request.urlopen", opener), \
                mock.patch("time.sleep"):
            with self.assertRaises(HubError) as cm:
                core.get("https://example.com/a")
        self.assertEqual(cm.exception.code, "network_unavailable")
        self.assertEqual(len(opener.requests), 3)

    def test_etag_304_returns_cached_body(self):
        core = self._core()
        opener = _FakeUrlopen([
            (200, {"ETag": '"abc123"'}, '{"stars": 5}'),
            (304, {"ETag": '"abc123"'}, ""),
        ])
        with mock.patch("urllib.request.urlopen", opener):
            first = core.get("https://example.com/a")
            second = core.get("https://example.com/a")
        self.assertEqual(first.body, '{"stars": 5}')
        self.assertEqual(second.body, '{"stars": 5}')
        self.assertTrue(second.from_cache)
        self.assertEqual(core.cache_hits, 1)
        sent = opener.requests[1].get_header("If-none-match")
        self.assertEqual(sent, '"abc123"')

    def test_head_returns_status(self):
        core = self._core()
        opener = _FakeUrlopen([(200, {}, "")])
        with mock.patch("urllib.request.urlopen", opener):
            self.assertEqual(core.head("https://github.com/"), 200)

    def test_head_failure_returns_none(self):
        core = self._core()
        opener = _FakeUrlopen([urllib.error.URLError("down")] * 3)
        with mock.patch("urllib.request.urlopen", opener), \
                mock.patch("time.sleep"):
            self.assertIsNone(core.head("https://github.com/"))


class TestCli(unittest.TestCase):
    def _run_cli(self, argv, routes):
        tmp = tempfile.mkdtemp()
        fake = FakeHttp(routes)
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"AGENT_HUB_HOME": tmp}), \
                mock.patch("agent_hub.cli.HttpCore",
                           lambda *a, **k: fake), \
                contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(err):
            code = cli_main(argv)
        return code, out.getvalue(), err.getvalue(), tmp

    def test_check_success_envelope(self):
        code, out, _, _ = self._run_cli(
            ["repo", "check", "Pandaeus54/zano-chain-health-monitor"],
            _small_repo_routes())
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["data"]["verdict"], "ACTIVE")

    def test_check_not_found_exit_65(self):
        routes = {"https://api.github.com/repos/nope/nope":
                  _resp(404, '{"message":"Not Found"}')}
        code, out, _, _ = self._run_cli(["repo", "check", "nope/nope"],
                                        routes)
        self.assertEqual(code, 65)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "repo_not_found")

    def test_invalid_slug_exit_65(self):
        code, out, _, _ = self._run_cli(["repo", "check", "notaslug"], {})
        self.assertEqual(code, 65)
        self.assertEqual(json.loads(out)["error"]["code"], "invalid_slug")

    def test_no_command_exit_64(self):
        code, out, err, _ = self._run_cli([], {})
        self.assertEqual(code, 64)

    def test_unknown_command_exit_2(self):
        with self.assertRaises(SystemExit) as cm:
            self._run_cli(["nonsense"], {})
        self.assertEqual(cm.exception.code, 2)

    def test_table_mode_is_not_json(self):
        code, out, _, _ = self._run_cli(
            ["repo", "check", "Pandaeus54/zano-chain-health-monitor",
             "--table"], _small_repo_routes())
        self.assertEqual(code, 0)
        self.assertIn("verdict", out)
        self.assertIn("ACTIVE", out)
        with self.assertRaises(ValueError):
            json.loads(out)

    def test_format_flag_overrides_global(self):
        code, out, _, _ = self._run_cli(
            ["--table", "repo", "check",
             "Pandaeus54/zano-chain-health-monitor", "--format", "json"],
            _small_repo_routes())
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])

    def test_llms_is_raw_text(self):
        code, out, _, _ = self._run_cli(["llms"], {})
        self.assertEqual(code, 0)
        self.assertTrue(out.startswith("# agent-hub"))
        with self.assertRaises(ValueError):
            json.loads(out)

    def test_savings_totals(self):
        code, out, _, tmp = self._run_cli(["savings"], {})
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIn("tokens_saved", payload["data"])
        self.assertEqual(payload["data"]["rate_usd_per_million_tokens"], 3.0)

    def test_doctor_all_ok(self):
        code, out, _, _ = self._run_cli(["doctor"], {})
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertTrue(payload["ok"])
        names = [c["name"] for c in payload["data"]["checks"]]
        self.assertIn("adapter:repo", names)

    def test_adapter_data_cannot_set_exit_code(self):
        # An adapter may return any data, including an exit_code field;
        # the process exit code stays 0 because only the core decides it.
        with tempfile.TemporaryDirectory() as tmp:
            folder = os.path.join(tmp, "demo")
            os.makedirs(folder)
            with open(os.path.join(folder, "adapter.py"), "w") as fh:
                fh.write(
                    "ADAPTER = {'name': 'demo', 'version': '0.1.0', "
                    "'description': 'd', 'requires': [], "
                    "'commands': {'ping': {'summary': 's', "
                    "'handler': lambda a, c: {'exit_code': 99}}}}\n")
            home = tempfile.mkdtemp()
            out = io.StringIO()
            with mock.patch.dict(os.environ, {
                    "AGENT_HUB_HOME": home,
                    "AGENT_HUB_ADAPTERS_DIR": tmp}), \
                    contextlib.redirect_stdout(out), \
                    contextlib.redirect_stderr(io.StringIO()):
                code = cli_main(["demo", "ping"])
            self.assertEqual(code, 0)
            payload = json.loads(out.getvalue())
            self.assertEqual(payload["data"]["exit_code"], 99)


class TestDocs(unittest.TestCase):
    def test_no_em_dash_in_docs(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        for name in ("README.md", "SKILL.md", "CHANGELOG.md",
                     "VERIFIKASI.md", "llms.txt"):
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("\u2014", text, name)

    def test_no_en_dash_in_docs(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        for name in ("README.md", "SKILL.md", "CHANGELOG.md",
                     "VERIFIKASI.md", "llms.txt"):
            path = os.path.join(root, name)
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            self.assertNotIn("\u2013", text, name)

    def test_skill_frontmatter_only_name_and_description(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        text = open(os.path.join(root, "SKILL.md"),
                    encoding="utf-8").read()
        self.assertTrue(text.startswith("---\n"))
        frontmatter = text.split("---")[1]
        keys = [line.split(":")[0].strip()
                for line in frontmatter.strip().split("\n") if line.strip()]
        self.assertEqual(keys, ["name", "description"])

    def test_plugin_schema_is_valid_json(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(root, "plugin.schema.json"),
                  encoding="utf-8") as fh:
            schema = json.load(fh)
        self.assertEqual(schema["required"],
                         ["name", "version", "description", "commands"])
        self.assertEqual(
            schema["properties"]["name"]["pattern"], "^[a-z0-9-]+$")


if __name__ == "__main__":
    unittest.main()
