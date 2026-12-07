# agent-hub

An agent-native command line hub: one JSON contract, one skill, thin
adapters per domain. Read-only, no authentication, stdlib-only Python.

agent-hub exists because an agent without a good tool wastes tokens.
Answering "is this repo healthy?" by opening a GitHub page costs
about 71,000 tokens of HTML for a handful of numbers. agent-hub
answers the same question with a small JSON snapshot, and records
what it saved in a local ledger so the value is measured, not claimed.

It is also a hub, not a single tool. The core owns the contract
(JSON envelope, exit codes, doctor, llms.txt, savings ledger). Each
domain is a thin adapter that only declares its commands and fetches
plain data. New domains attach later without rewriting the core.

## Install

Requires Python 3.8 or newer. No third-party dependencies.

```sh
git clone https://github.com/Pandaeus54/agent-hub
cd agent-hub
pip install -e .
```

Or run without installing:

```sh
PYTHONPATH=src python3 -m agent_hub repo check torvalds/linux
```

## Usage

```sh
agent-hub repo check <owner/repo> [--format json|table]
agent-hub repo trending [--since daily|weekly|monthly] [--language <lang>]
agent-hub doctor
agent-hub savings [--rate <usd per 1 million tokens>]
agent-hub llms
```

Global flags: `--json` (default), `--table` (human table),
`--verbose` (log to stderr), `--timeout SECONDS` (default 30),
`--no-cache` (skip the ETag cache). There is no `--once` flag yet;
every command is one-shot by design.

### repo check

Snapshot the health of one public repository.

```sh
agent-hub repo check torvalds/linux
```

Output (JSON, abridged):

```json
{
  "ok": true,
  "data": {
    "full_name": "torvalds/linux",
    "stars": 257616,
    "forks": 67173,
    "open_issues": 3,
    "open_issues_label": "issues+PRs combined (PR count unknown)",
    "contributors": "unavailable",
    "last_commit": {"sha": "...", "date": "2026-12-06T22:33:56Z"},
    "verdict": "ACTIVE",
    "verdict_reason": "last activity 0 day(s) ago",
    "api_calls": 4
  }
}
```

The verdict is a recency tier only: ACTIVE (last activity 30 days
or fewer), QUIET (31-180), STALE (181-365), ABANDONED (over 365 days,
or archived, or disabled), UNKNOWN (no commit or push date). There is
no composite health score; a combined score would be invented math.

Honest limits, all verified during the spike:

- A check makes at most 4 API calls: 2 required (repository,
  newest commit) and 2 optional (contributors, open PRs).
- Contributor count is best-effort. GitHub answers 403 "list too
  large" for huge repositories; that means "unavailable", never 0,
  and the command still succeeds.
- A 404 on the pulls endpoint means "pulls not available" (the repo
  does not use GitHub pull requests), not 0.
- `open_issues_count` from the API mixes issues and pull requests.
  It is reported as a combined number unless the open PR count is
  known, in which case the pure issue count is reported.
- The license field is reported verbatim. GitHub returns
  NOASSERTION even for repositories that have a LICENSE file, so
  NOASSERTION does not mean there is no license.

### repo trending

```sh
agent-hub repo trending --since weekly --language python
```

Parses the GitHub Trending page. Rows are validated strictly
(valid owner/repo plus an integer stars count); rows that fail are
dropped. Fewer than 5 valid rows means the feed is DEGRADED and the
command fails honestly instead of returning a partial list.

If the HTML feed cannot be parsed, the command falls back to the
search API (new repositories by stars, last 30 days). The fallback
output is labeled "new repos by stars (fallback, bukan trending)"
and is never called trending.

### doctor

Checks Python, reachability of api.github.com and github.com, the
quota status, every registered adapter, and whether the home
directory is writable. Exit 0 when everything is OK, 1 otherwise.

### savings

Totals the local ledger at `~/.agent-hub/savings.jsonl`. Tokens are
estimated as bytes divided by 4 (stated as an estimate, never a
measurement). Dollars are computed at read time from a reference
rate, default $3.00 per 1 million tokens, always printed next to the
dollar figure; change it with `--rate`.

Entries whose counterfactual could not be measured are recorded as
"unknown", never as 0. One entry per (command, key) per UTC day,
at most 50 counted entries per day.

### llms

Prints the llms.txt the core renders from the registered adapters.
This is the one command that does not use the JSON envelope: the
output is a plain-text document, meant to be read as-is or
redirected to a file (`agent-hub llms > llms.txt`).

## Output contract

Every command prints one JSON object to stdout:

- Success: `{"ok": true, "data": {...}}`
- Failure: `{"ok": false, "error": {"code", "message", "suggestion", "details"}}`

Logs and warnings go to stderr, never to stdout. The `llms`
command is the one documented exception (plain text).

Exit codes follow sysexits: 0 success, 1 general failure, 2 misuse,
64 usage, 65 data or input (bad slug, repo not found), 69
unavailable (network down, API down, quota exhausted; the reset time
is included in details when known), 74 I/O, 77 permission,
78 config (invalid adapter).

Timeout is 30 seconds by default. Retries (at most 2, with
backoff) happen only for 5xx responses and timeouts. 403 and 404
are never retried.

## Quota

GitHub API calls without authentication share a 60 requests per
hour budget. That budget is scarce and shared with other traffic
from the same egress, so agent-hub treats it as scarce: an ETag
cache, at most 4 API calls per check, and a /rate_limit read before
each batch.

A conditional request avoids re-downloading unchanged data.
GitHub documents that a 304 response does not count against the
rate limit, and that /rate_limit itself is free, but neither could
be verified from the build environment: quota numbers there move up
and down between consecutive calls because the egress IPs rotate.
So no quota saving is ever promised; the cache is there to avoid
re-downloading unchanged data, and the quota is treated as scarce
regardless.

## The hub: core and adapters

```
src/agent_hub/          core: envelope, exit codes, HTTP, ledger,
                        doctor, llms.txt, adapter discovery
src/agent_hub/adapters/ one folder per domain
  repo/adapter.py       the repo adapter (check, trending)
plugin.schema.json      the adapter contract, in JSON Schema
```

An adapter is a Python module at `adapters/<name>/adapter.py`
exposing one dict named `ADAPTER`: name (`^[a-z0-9-]+$`, unique),
version (semver), description (one sentence), requires (list of
resource names doctor can check without reading their contents),
and commands (each with a summary, an argument list, and a handler).
Handlers take `(args, ctx)` and return a plain dict; the core wraps
it in the envelope and chooses the exit code. Adapters never print
to stdout, never set an exit code, never touch the ledger directly,
and never fetch over the network except through the HTTP object on
ctx. An invalid adapter is skipped with a warning; the core never
crashes because one adapter is broken.

Extra adapter directories can be added with the
`AGENT_HUB_ADAPTERS_DIR` environment variable (colon-separated).
The home directory (cache + savings ledger) can be moved with
`AGENT_HUB_HOME` (default `~/.agent-hub`).

Future adapters, designed but not built yet: `zano check` /
`zano history` (chain health, from the Zano Quest work) and
`makefun status` / `makefun leaderboard` (which declares a
`makefun-api-key` requirement that doctor checks by file existence
and mode only, without reading its contents). Both attach with zero
changes to the core.

## Privacy

agent-hub performs GET requests to public endpoints only. It stores
no credentials, no secrets, and no tracking data. The only local
files are under `~/.agent-hub/`: the ETag cache and the savings
ledger. The ledger stores tokens only, never dollars and never
secrets.

## What is not in v0.1

- `find-skill` (searching skills.sh) was dropped: skills.sh has no
  stable API. skills.sh remains the manual publish target for the
  SKILL.md in this repository.
- `--once` is postponed: every command is one-shot, and the flag
  arrives with a watch mode in the future. It is not faked.
- No composite health score, no commit velocity claims, no
  authentication, no writes of any kind.

## SKILL.md

The repository ships a `SKILL.md` (frontmatter: name and
description only, per the anthropics spec) so agents can discover
and use this CLI through skills.sh. See `SKILL.md`.
