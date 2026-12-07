---
name: agent-hub
description: Agent-native command line hub for public repository health and trending repos, with a JSON contract, a doctor command, and a measured savings ledger. Use when an agent needs a repo health snapshot, the trending list, or an environment check without opening GitHub pages.
---

# agent-hub

agent-hub is a read-only, stdlib-only Python CLI. It performs GET
requests to public endpoints only. It never authenticates, never
signs in, never writes to any service, and never tracks users.

## When to use it

Use agent-hub when you need, from a terminal or from another agent:

- A health snapshot of one public GitHub repository (`repo check`).
- The GitHub Trending list (`repo trending`).
- An environment and quota check (`doctor`).
- The measured token savings of using the CLI (`savings`).
- The llms.txt describing the hub (`llms`).

Do not use it for private repositories (it has no authentication),
for writing anything to GitHub, or for searching skills.sh (there
is no find-skill command in v0.1; skills.sh has no stable API).

## Commands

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
every command is one-shot.

## Output contract

Every command prints one JSON object to stdout:

- Success: `{"ok": true, "data": {...}}`
- Failure: `{"ok": false, "error": {"code", "message", "suggestion", "details"}}`

Logs and warnings go to stderr, never to stdout. The `llms`
command is the one exception: it prints plain text.

Exit codes (sysexits): 0 success, 1 general failure, 2 misuse,
64 usage, 65 data or input (bad slug, repo not found), 69
unavailable (network down, API down, quota exhausted; the reset
time is included in details when known), 74 I/O, 77 permission,
78 config (invalid adapter).

## repo check: what the fields mean

- `verdict`: a recency tier only. ACTIVE (last activity 30 days or
  fewer), QUIET (31-180), STALE (181-365), ABANDONED (over 365
  days, or archived, or disabled), UNKNOWN (no commit or push
  date). There is no composite health score.
- `open_issues`: pure issue count when the open PR count is known,
  otherwise the API combined issues+PRs count; the label field
  says which one it is.
- `contributors`: best-effort. 403 "list too large" means
  "unavailable", never 0.
- `open_prs`: 404 means "not available" (the repo does not use
  GitHub pull requests), not 0.
- `license_spdx`: reported verbatim. NOASSERTION does not mean the
  repository has no LICENSE file.
- `api_calls`: at most 4 (2 required, 2 optional). `cache_hits`
  counts 304 responses served from the ETag cache.

## repo trending: what the fields mean

- `source` is either `trending-html` (parsed from the GitHub
  Trending page) or `search-fallback`. The fallback is labeled
  "new repos by stars (fallback, bukan trending)" and is never
  called trending.
- Fewer than 5 valid rows means the feed is DEGRADED and the
  command fails honestly instead of returning a partial list.

## Quota

GitHub API calls without authentication share a 60 requests per
hour budget that is scarce and shared with other traffic from the
same egress. agent-hub keeps an ETag cache, makes at most 4 API
calls per check, and reads /rate_limit before each batch. A
conditional request avoids re-downloading unchanged data; whether
a 304 response counts against the quota cannot be guaranteed from
every environment, so it is never promised.

## Savings

`savings` totals the local ledger at `~/.agent-hub/savings.jsonl`.
Tokens are estimated as bytes divided by 4 (stated as an estimate,
never a measurement). Dollars use a reference rate, default $3.00
per 1 million tokens, always printed next to the dollar figure.
Entries whose counterfactual could not be measured are recorded
as "unknown", never as 0. One entry per (command, key) per UTC
day, at most 50 counted entries per day.

## The hub

The core owns the contract, exit codes, HTTP layer (ETag cache,
quota guard, retry), savings ledger, doctor, and llms.txt. Each
domain is a thin adapter under `adapters/<name>/adapter.py`
exposing an `ADAPTER` dict (see `plugin.schema.json`). Adapters
return plain dicts; the core wraps them. An invalid adapter is
skipped with a warning and the core keeps running. Future
adapters attach with zero core changes.

## Privacy

GET requests to public endpoints only. No credentials, no secrets,
no tracking. Local files live under `~/.agent-hub/` (ETag cache
and savings ledger).
