"""HTTP layer for the agent-hub core.

Only GET is ever performed (the CLI is read-only). Every adapter must go
through this layer so the quota guard and the ETag cache apply to every
domain, as required by SPIKE-RESULT.md binding condition 3.

Honesty note on quota: GitHub documents that a conditional request which
returns 304 does not count against the rate limit, and that /rate_limit
itself is free. From this environment that could not be verified: quota
numbers move up and down between consecutive calls because the egress
IPs rotate and the 60/hour budget is shared. So this layer treats quota
as scarce and shared, caches aggressively, and never promises a 304
saves quota. A conditional request avoids re-downloading unchanged data;
that is all that is claimed.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.request

from .errors import EXIT_UNAVAILABLE, HubError

USER_AGENT = "agent-hub/0.1.0"
DEFAULT_TIMEOUT = 30
MAX_RETRIES = 2
MAX_CACHE_ENTRIES = 200

# A conditional request that returns 304 means "nothing changed": the
# cached body is still current. The cache file is plain JSON, keyed by
# URL, storing the ETag and the body text.
_CACHE_VERSION = 1


class Response:
    """One HTTP response, as the caller sees it."""

    def __init__(self, status, headers, body, from_cache=False):
        self.status = status
        self.headers = headers  # email.message.Message, case-insensitive .get()
        self.body = body  # str, decoded as UTF-8 with replacement
        self.from_cache = from_cache

    @property
    def etag(self):
        return self.headers.get("ETag")

    @property
    def rate_remaining(self):
        value = self.headers.get("X-RateLimit-Remaining")
        try:
            return int(value) if value is not None else None
        except ValueError:
            return None

    @property
    def rate_reset(self):
        value = self.headers.get("X-RateLimit-Reset")
        try:
            return int(value) if value is not None else None
        except ValueError:
            return None

    def is_rate_limited(self):
        if self.status != 403:
            return False
        if self.rate_remaining == 0:
            return True
        return "rate limit" in self.body.lower()


class HttpCore:
    """GET-only HTTP client with ETag cache, quota guard, and retry."""

    def __init__(self, cache_dir, timeout=DEFAULT_TIMEOUT, verbose=False,
                 no_cache=False):
        self.cache_dir = cache_dir
        self.cache_file = os.path.join(cache_dir, "cache.json")
        self.timeout = timeout
        self.verbose = verbose
        self.no_cache = no_cache
        self.calls_made = 0
        self.api_calls = 0  # api.github.com calls, excluding /rate_limit
        self.cache_hits = 0
        self.last_quota = None  # {"core_remaining", "core_reset", ...}
        self._cache = self._load_cache()

    # -- cache ---------------------------------------------------------

    def _load_cache(self):
        if self.no_cache:
            return {}
        try:
            with open(self.cache_file, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and data.get("version") == _CACHE_VERSION:
                return data.get("entries", {})
        except (OSError, ValueError):
            pass
        return {}

    def _save_cache(self):
        if self.no_cache:
            return
        try:
            os.makedirs(self.cache_dir, exist_ok=True)
            entries = self._cache
            if len(entries) > MAX_CACHE_ENTRIES:
                oldest = sorted(entries.items(),
                                key=lambda kv: kv[1].get("fetched_at", ""))
                for key, _ in oldest[:len(entries) - MAX_CACHE_ENTRIES]:
                    del entries[key]
            tmp = self.cache_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"version": _CACHE_VERSION, "entries": entries}, fh)
            os.replace(tmp, self.cache_file)
        except OSError:
            # A cache that cannot be written must not fail a read.
            if self.verbose:
                self._log("warning: could not write cache file")

    # -- logging -------------------------------------------------------

    def _log(self, message):
        if self.verbose:
            print("[agent-hub] " + message, file=sys.stderr)

    # -- quota ---------------------------------------------------------

    def refresh_quota(self):
        """Read /rate_limit (documented as free) and remember the numbers.

        Returns a dict with core_remaining, core_reset, search_remaining,
        or None when the endpoint itself cannot be reached. The numbers
        are advisory: from this environment they fluctuate between calls.
        """
        try:
            resp = self.get("https://api.github.com/rate_limit",
                            use_cache=False)
        except HubError:
            return None
        if resp.status != 200:
            return None
        try:
            data = json.loads(resp.body)
        except ValueError:
            return None
        core = data.get("resources", {}).get("core", {})
        search = data.get("resources", {}).get("search", {})
        quota = {
            "core_remaining": core.get("remaining"),
            "core_reset": core.get("reset"),
            "search_remaining": search.get("remaining"),
            "search_reset": search.get("reset"),
        }
        self.last_quota = quota
        return quota

    def guard_quota(self, minimum=1, resource="core"):
        """Fail honestly before a batch when the quota is exhausted.

        Raises HubError(69) when the remaining budget for the resource
        is 0. Warns on stderr when it is below the minimum the batch
        needs. When the quota cannot be read at all, the batch proceeds
        with a warning instead of failing: a broken guard must not block
        a possibly fine request.
        """
        quota = self.refresh_quota()
        if quota is None:
            self._log("warning: could not read quota, proceeding")
            return
        key = resource + "_remaining"
        remaining = quota.get(key)
        if remaining is None:
            return
        if remaining <= 0:
            reset = quota.get(resource + "_reset")
            raise HubError(
                "quota_exhausted",
                "GitHub API quota for %s is exhausted (0 remaining)" % resource,
                "Wait until the reset time, or retry later. Quota is shared "
                "and scarce without authentication.",
                {"resource": resource, "reset": reset},
                EXIT_UNAVAILABLE,
            )
        if remaining < minimum:
            self._log("warning: %s quota low: %d remaining, batch needs %d"
                      % (resource, remaining, minimum))

    # -- fetch ---------------------------------------------------------

    def head(self, url):
        """One HEAD request. Returns the HTTP status, or None on failure.

        Used by `doctor` to check reachability without downloading a
        page. Retries follow the same rule as GET: 5xx and timeouts
        only, at most MAX_RETRIES times.
        """
        attempt = 0
        while True:
            attempt += 1
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": USER_AGENT}, method="HEAD")
                with urllib.request.urlopen(req,
                                           timeout=self.timeout) as resp:
                    return resp.status
            except urllib.error.HTTPError as err:
                if err.code >= 500 and attempt <= MAX_RETRIES:
                    time.sleep(attempt)
                    continue
                return err.code
            except (urllib.error.URLError, TimeoutError, OSError):
                if attempt <= MAX_RETRIES:
                    time.sleep(attempt)
                    continue
                return None

    def get(self, url, headers=None, use_cache=True):
        """Perform one GET. Returns a Response for every HTTP status.

        Raises HubError only for transport failure (network down, DNS,
        timeout after retries) or for a 5xx that survives retries.
        4xx responses are returned, never raised, so the caller can
        tell "not found" from "forbidden" from "too large".
        """
        use_cache = use_cache and not self.no_cache
        cached = self._cache.get(url) if use_cache else None
        request_headers = {"User-Agent": USER_AGENT}
        if headers:
            request_headers.update(headers)
        if cached and cached.get("etag"):
            request_headers["If-None-Match"] = cached["etag"]

        attempt = 0
        while True:
            attempt += 1
            try:
                req = urllib.request.Request(url, headers=request_headers)
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    status = resp.status
                    resp_headers = resp.headers
                    body = resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as err:
                status = err.code
                resp_headers = err.headers
                try:
                    body = err.read().decode("utf-8", "replace")
                except OSError:
                    body = ""
                if status >= 500 and attempt <= MAX_RETRIES:
                    self._log("retry %d/%d for %s (HTTP %d)"
                              % (attempt, MAX_RETRIES, url, status))
                    time.sleep(attempt)
                    continue
            except (urllib.error.URLError, TimeoutError, OSError) as err:
                if attempt <= MAX_RETRIES:
                    self._log("retry %d/%d for %s (%s)"
                              % (attempt, MAX_RETRIES, url, err))
                    time.sleep(attempt)
                    continue
                raise HubError(
                    "network_unavailable",
                    "Could not reach %s: %s" % (url, err),
                    "Check the network connection and retry.",
                    {"url": url},
                    EXIT_UNAVAILABLE,
                )
            break

        self.calls_made += 1
        if "api.github.com" in url and "/rate_limit" not in url:
            self.api_calls += 1
        response = Response(status, resp_headers, body)

        # Track quota from API responses.
        if "api.github.com" in url and response.rate_remaining is not None:
            self.last_quota = {
                "core_remaining": response.rate_remaining,
                "core_reset": response.rate_reset,
                "search_remaining": None,
                "search_reset": None,
            }

        if status == 304 and cached is not None:
            self.cache_hits += 1
            self._log("cache hit (304): %s" % url)
            return Response(200, resp_headers, cached["body"], from_cache=True)

        if status == 200 and use_cache:
            etag = response.etag
            if etag:
                self._cache[url] = {
                    "etag": etag,
                    "body": body,
                    "fetched_at": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                                time.gmtime()),
                }
                self._save_cache()

        if status >= 500:
            raise HubError(
                "upstream_error",
                "Upstream returned HTTP %d for %s" % (status, url),
                "Retry later; the failure is on the server side.",
                {"url": url, "status": status},
                EXIT_UNAVAILABLE,
            )

        return response
