"""Repo adapter for agent-hub: GitHub public repository health.

Commands:
- repo check <owner/repo> [--format json|table]
- repo trending [--since daily|weekly/monthly] [--language <lang>]

All data comes from public GET requests, no authentication. The
adapter returns plain dicts; the core wraps them in the JSON envelope,
chooses the exit code, and records the savings ledger.
"""

import datetime
import json
import re
from html.parser import HTMLParser
from urllib.parse import quote

from agent_hub.errors import AdapterError, EXIT_DATA, EXIT_UNAVAILABLE
from agent_hub.ledger import estimate_tokens

API_BASE = "https://api.github.com"
TRENDING_BASE = "https://github.com/trending"

SLUG_RE = re.compile(r"^[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")
PART_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
LANG_RE = re.compile(r"^[a-z0-9+#.\-]+$", re.IGNORECASE)
STARS_RE = re.compile(r"([\d,]+)\s+stars\s+(today|this week|this month)")
REPO_LINK_RE = re.compile(r"^/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+$")

# Recency tiers for the check verdict. Day 30 belongs to ACTIVE: the
# spike text says "less than 30 days" for ACTIVE and "31-180" for
# QUIET, leaving day 30 undefined, so this adapter defines the
# boundary as age <= 30 days. There is no composite health score.
ACTIVE_DAYS = 30
QUIET_DAYS = 180
STALE_DAYS = 365


def _parse_iso8601(value):
    if not value:
        return None
    try:
        return datetime.datetime.strptime(
            value, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


def _age_days(moment, now):
    if moment is None:
        return None
    delta = now - moment
    return delta.days


def _verdict(activity_date, archived, disabled, now):
    if disabled:
        return "ABANDONED", "repository is disabled"
    if archived:
        return "ABANDONED", "repository is archived"
    if activity_date is None:
        return "UNKNOWN", "no commit or push date available"
    age = _age_days(activity_date, now)
    if age is None or age < 0:
        return "UNKNOWN", "activity date is in the future or unreadable"
    if age <= ACTIVE_DAYS:
        return "ACTIVE", "last activity %d day(s) ago" % age
    if age <= QUIET_DAYS:
        return "QUIET", "last activity %d day(s) ago" % age
    if age <= STALE_DAYS:
        return "STALE", "last activity %d day(s) ago" % age
    return "ABANDONED", "last activity %d day(s) ago" % age


def _count_from_link(headers, items):
    """Count a collection from one page plus the Link header.

    With per_page=1 the last page number equals the total count.
    Returns (count or None, note).
    """
    link = headers.get("Link") if headers is not None else None
    if link:
        match = re.search(r'<[^>]*[?&]page=(\d+)[^>]*>;\s*rel="last"',
                          link)
        if match:
            return int(match.group(1)), "from Link header last page"
    if isinstance(items, list):
        return len(items), "single page, no Link header"
    return None, "unreadable response"


def _check_rate_limited(resp):
    if resp.status == 403 and resp.is_rate_limited():
        reset = resp.rate_reset
        raise AdapterError(
            "quota_exhausted",
            "GitHub API quota is exhausted",
            "Wait until the reset time and retry. Quota is shared and "
            "scarce without authentication.",
            {"reset": reset},
            EXIT_UNAVAILABLE,
        )


def _valid_slug(slug):
    if not slug or not SLUG_RE.match(slug):
        return False
    for part in slug.split("/"):
        if part in (".", "..") or part.startswith(".") or part.endswith("."):
            return False
    return True


def check_handler(args, ctx):
    slug = args.get("slug", "")
    if not _valid_slug(slug):
        raise AdapterError(
            "invalid_slug",
            "Slug %r is not a valid owner/repo slug" % slug,
            "Use the form owner/repo, for example torvalds/linux.",
            {"slug": slug},
            EXIT_DATA,
        )

    api_before = ctx.http.api_calls
    ctx.http.guard_quota(minimum=2, resource="core")

    # Call 1 (required): repository metadata.
    resp = ctx.http.get(API_BASE + "/repos/" + slug)
    _check_rate_limited(resp)
    if resp.status == 404:
        raise AdapterError(
            "repo_not_found",
            "Repository %s was not found" % slug,
            "Check the owner and repo spelling.",
            {"slug": slug},
            EXIT_DATA,
        )
    if resp.status != 200:
        raise AdapterError(
            "repo_unavailable",
            "GitHub returned HTTP %d for repository %s"
            % (resp.status, slug),
            "Retry later; the failure is on the server side.",
            {"slug": slug, "status": resp.status},
            EXIT_UNAVAILABLE,
        )
    try:
        repo = json.loads(resp.body)
    except ValueError:
        raise AdapterError(
            "bad_response",
            "GitHub returned an unreadable response for %s" % slug,
            "Retry later.",
            {"slug": slug},
            EXIT_UNAVAILABLE,
        )

    # Call 2 (required): newest commit.
    last_commit = None
    commit_note = None
    resp = ctx.http.get(API_BASE + "/repos/" + slug + "/commits?per_page=1")
    _check_rate_limited(resp)
    if resp.status == 200:
        try:
            commits = json.loads(resp.body)
        except ValueError:
            commits = None
        if isinstance(commits, list) and commits:
            first = commits[0]
            commit = first.get("commit", {}) or {}
            committer = commit.get("committer", {}) or {}
            last_commit = {
                "sha": first.get("sha"),
                "date": committer.get("date"),
                "message": (commit.get("message") or "").split("\n")[0],
            }
    elif resp.status == 404:
        commit_note = "repository has no commits"
    else:
        commit_note = "commits endpoint returned HTTP %d" % resp.status

    # Call 3 (optional, best-effort): contributor count.
    contributors = "unavailable"
    contributors_note = None
    resp = ctx.http.get(
        API_BASE + "/repos/" + slug + "/contributors?per_page=1")
    if resp.status == 200:
        try:
            items = json.loads(resp.body)
        except ValueError:
            items = None
        count, note = _count_from_link(resp.headers, items)
        if count is not None:
            contributors = count
            contributors_note = note
        else:
            contributors_note = note
    elif resp.status == 403:
        contributors_note = "unavailable (403: list too large or forbidden)"
    else:
        contributors_note = ("unavailable (HTTP %d)" % resp.status)

    # Call 4 (optional): open pull requests.
    open_prs = "unavailable"
    prs_note = None
    resp = ctx.http.get(
        API_BASE + "/repos/" + slug + "/pulls?state=open&per_page=1")
    if resp.status == 200:
        try:
            items = json.loads(resp.body)
        except ValueError:
            items = None
        count, note = _count_from_link(resp.headers, items)
        if count is not None:
            open_prs = count
            prs_note = note
        else:
            prs_note = note
    elif resp.status == 404:
        open_prs = "not available"
        prs_note = "repository does not use GitHub pull requests (404)"
    elif resp.status == 403:
        prs_note = "unavailable (403)"
    else:
        prs_note = "unavailable (HTTP %d)" % resp.status

    # Activity date: newest commit first, pushed_at second.
    now = datetime.datetime.now(datetime.timezone.utc)
    activity_date = None
    activity_source = None
    if last_commit and last_commit.get("date"):
        activity_date = _parse_iso8601(last_commit["date"])
        activity_source = "last commit"
    if activity_date is None and repo.get("pushed_at"):
        activity_date = _parse_iso8601(repo.get("pushed_at"))
        activity_source = "pushed_at"
    verdict, verdict_reason = _verdict(
        activity_date, bool(repo.get("archived")), bool(repo.get("disabled")),
        now)
    if commit_note and activity_source is None:
        verdict_reason = commit_note

    # Open issues: the API count mixes issues and PRs.
    combined = repo.get("open_issues_count")
    if isinstance(open_prs, int) and isinstance(combined, int):
        open_issues = combined - open_prs
        issues_label = "issues only (open PRs subtracted)"
    else:
        open_issues = combined
        issues_label = "issues+PRs combined (PR count unknown)"

    license_info = repo.get("license") or {}
    license_spdx = license_info.get("spdx_id")
    license_note = None
    if license_spdx in (None, "NOASSERTION"):
        license_note = ("reported verbatim; NOASSERTION does not mean the "
                        "repository has no LICENSE file")

    parent = None
    if repo.get("fork") and isinstance(repo.get("parent"), dict):
        parent = repo["parent"].get("full_name")

    quota = ctx.http.last_quota
    data = {
        "full_name": repo.get("full_name"),
        "description": repo.get("description"),
        "html_url": repo.get("html_url"),
        "stars": repo.get("stargazers_count"),
        "forks": repo.get("forks_count"),
        "watchers": repo.get("subscribers_count"),
        "open_issues": open_issues,
        "open_issues_label": issues_label,
        "open_prs": open_prs,
        "open_prs_note": prs_note,
        "contributors": contributors,
        "contributors_note": contributors_note,
        "last_commit": last_commit,
        "pushed_at": repo.get("pushed_at"),
        "created_at": repo.get("created_at"),
        "activity_date": (activity_date.strftime("%Y-%m-%dT%H:%M:%SZ")
                          if activity_date else None),
        "activity_source": activity_source,
        "language": repo.get("language"),
        "license_spdx": license_spdx,
        "license_note": license_note,
        "topics": repo.get("topics") or [],
        "default_branch": repo.get("default_branch"),
        "fork": bool(repo.get("fork")),
        "fork_parent": parent,
        "archived": bool(repo.get("archived")),
        "disabled": bool(repo.get("disabled")),
        "verdict": verdict,
        "verdict_reason": verdict_reason,
        "quota": quota,
        "api_calls": ctx.http.api_calls - api_before,
        "cache_hits": ctx.http.cache_hits,
    }

    # Savings: the counterfactual (the repo HTML page the agent would
    # have fetched) is not measured by this command, so the ledger
    # records "unknown" rather than an invented number.
    ctx.set_savings(counterfactual_tokens=None, key="repo:" + slug)
    return data


class _TrendingParser(HTMLParser):
    """Parse github.com/trending article rows with the stdlib only."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self._in_article = False
        self._in_h2 = False
        self._in_p = False
        self._p_done = False
        self._in_lang = False
        self._in_span = False
        self._current = None
        self._p_text = []
        self._span_text = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "article" and "Box-row" in attrs.get("class", ""):
            self._in_article = True
            self._current = {"full_name": None, "description": "",
                             "stars_today": None, "language": None}
            self._p_text = []
            self._p_done = False
            return
        if not self._in_article:
            return
        if tag == "h2":
            self._in_h2 = True
        elif tag == "a" and self._in_h2:
            href = attrs.get("href", "")
            if REPO_LINK_RE.match(href):
                self._current["full_name"] = href.lstrip("/")
        elif tag == "p" and not self._p_done:
            self._in_p = True
        elif tag == "span" and attrs.get("itemprop") == "programmingLanguage":
            self._in_lang = True
        elif tag == "span":
            self._in_span = True
            self._span_text = []

    def handle_endtag(self, tag):
        if tag == "article" and self._in_article:
            self._in_article = False
            self._in_h2 = False
            self._in_p = False
            self._in_lang = False
            self._in_span = False
            if self._current is not None:
                desc = " ".join(self._p_text).strip()
                desc = re.sub(r"^(Sponsor Star|Sponsor)\s*", "", desc)
                self._current["description"] = re.sub(r"\s+", " ", desc)
                self.rows.append(self._current)
            self._current = None
            return
        if not self._in_article:
            return
        if tag == "h2":
            self._in_h2 = False
        elif tag == "p":
            self._in_p = False
            self._p_done = True
        elif tag == "span" and self._in_lang:
            self._in_lang = False
        elif tag == "span" and self._in_span:
            text = "".join(self._span_text)
            match = STARS_RE.search(text)
            if match:
                self._current["stars_today"] = int(
                    match.group(1).replace(",", ""))
            self._in_span = False

    def handle_data(self, data):
        if not self._in_article or self._current is None:
            return
        if self._in_p:
            self._p_text.append(data)
        elif self._in_lang:
            lang = data.strip()
            if lang:
                self._current["language"] = lang
        elif self._in_span:
            self._span_text.append(data)


def _parse_trending_html(html):
    """Return (valid_rows, dropped_count)."""
    parser = _TrendingParser()
    parser.feed(html)
    valid = []
    dropped = 0
    for row in parser.rows:
        name = row.get("full_name")
        stars = row.get("stars_today")
        if name and _valid_slug(name) and isinstance(stars, int):
            row["html_url"] = "https://github.com/" + name
            valid.append(row)
        else:
            dropped += 1
    return valid, dropped


def _search_fallback(ctx, since, language):
    """Search API fallback, honestly labeled, never called trending."""
    today = datetime.datetime.now(datetime.timezone.utc).date()
    created = (today - datetime.timedelta(days=30)).isoformat()
    query = "created:>%s" % created
    if language:
        query += " language:%s" % language
    url = (API_BASE + "/search/repositories?q=" + quote(query, safe="")
           + "&sort=stars&order=desc&per_page=10")
    ctx.http.guard_quota(minimum=1, resource="search")
    resp = ctx.http.get(url)
    _check_rate_limited(resp)
    if resp.status != 200:
        raise AdapterError(
            "trending_unavailable",
            "Trending feed and search fallback both failed "
            "(search HTTP %d)" % resp.status,
            "Retry later; the failure is on the server side.",
            {"status": resp.status},
            EXIT_UNAVAILABLE,
        )
    try:
        payload = json.loads(resp.body)
    except ValueError:
        raise AdapterError(
            "bad_response",
            "Search API returned an unreadable response",
            "Retry later.",
            {},
            EXIT_UNAVAILABLE,
        )
    repos = []
    for item in payload.get("items", [])[:10]:
        repos.append({
            "full_name": item.get("full_name"),
            "description": item.get("description") or "",
            "stars": item.get("stargazers_count"),
            "language": item.get("language"),
            "html_url": item.get("html_url"),
            "created_at": item.get("created_at"),
        })
    return {
        "source": "search-fallback",
        "label": "new repos by stars (fallback, bukan trending)",
        "since": since,
        "language": language or None,
        "repos": repos,
        "rows_valid": len(repos),
        "rows_dropped": 0,
        "quota": ctx.http.last_quota,
        "api_calls": ctx.http.api_calls,
    }


def trending_handler(args, ctx):
    since = args.get("since") or "daily"
    language = (args.get("language") or "").strip().lower()
    if language and not LANG_RE.match(language):
        raise AdapterError(
            "invalid_language",
            "Language %r is not a valid trending language" % language,
            "Use a plain language name, for example python or rust.",
            {"language": language},
            EXIT_DATA,
        )

    path = TRENDING_BASE
    if language:
        path += "/" + quote(language, safe="")
    url = path + "?since=" + since
    resp = ctx.http.get(url)
    if resp.status != 200:
        ctx.log("trending HTML returned HTTP %d, using search fallback"
                % resp.status)
        return _search_fallback(ctx, since, language)

    valid, dropped = _parse_trending_html(resp.body)
    if len(valid) < 5:
        ctx.log("trending HTML parsed only %d valid rows, using search "
                "fallback" % len(valid))
        return _search_fallback(ctx, since, language)

    # Savings: the counterfactual is measured here, because the CLI
    # itself fetched the HTML page the agent would have had to read.
    ctx.set_savings(
        counterfactual_tokens=estimate_tokens(len(resp.body.encode("utf-8"))),
        key="repo:trending:%s:%s" % (since, language or "all"),
    )
    return {
        "source": "trending-html",
        "label": "GitHub Trending",
        "since": since,
        "language": language or None,
        "repos": valid,
        "rows_valid": len(valid),
        "rows_dropped": dropped,
        "quota": ctx.http.last_quota,
        "api_calls": ctx.http.api_calls,
    }


ADAPTER = {
    "name": "repo",
    "version": "0.1.0",
    "description": "GitHub public repository health: check one repo, "
                   "or list trending repos.",
    "requires": [],
    "commands": {
        "check": {
            "summary": "Snapshot the health of one public repository.",
            "args": [
                {"name": "slug", "required": True,
                 "help": "Repository slug as owner/repo."},
                {"name": "format", "required": False,
                 "help": "Output format: json (default) or table.",
                 "choices": ["json", "table"]},
            ],
            "handler": check_handler,
        },
        "trending": {
            "summary": "List trending public repositories.",
            "args": [
                {"name": "since", "required": False,
                 "help": "Window: daily, weekly, or monthly.",
                 "choices": ["daily", "weekly", "monthly"],
                 "default": "daily"},
                {"name": "language", "required": False,
                 "help": "Filter by programming language, e.g. python."},
            ],
            "handler": trending_handler,
        },
    },
}
