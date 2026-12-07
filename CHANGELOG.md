# Changelog

## 0.1.0 - 2026-12-07

First release.

- Core hub: JSON envelope contract (`{"ok": true, "data": {...}}` /
  `{"ok": false, "error": {...}}`), sysexits exit codes, adapter
  discovery and validation against `plugin.schema.json`, `doctor`,
  `savings`, `llms`.
- HTTP layer: GET-only, ETag cache, quota guard via `/rate_limit`,
  30 second timeout, at most 2 retries for 5xx and timeouts only.
- Savings ledger: local JSONL, tokens only, byte/4 estimator
  stated as an estimate, USD at a stated reference rate
  (default $3.00 per 1 million tokens), one entry per (command,
  key) per day, at most 50 counted entries per day, "unknown"
  when the counterfactual cannot be measured.
- Repo adapter: `repo check` (at most 4 API calls, recency-tier
  verdict, honest limits on contributors, pulls, issues, and
  license) and `repo trending` (strict HTML parsing, DEGRADED
  below 5 valid rows, honestly labeled search-API fallback).
- `SKILL.md` (frontmatter: name and description only) and a
  core-generated `llms.txt`.
- Not built in v0.1: `find-skill` (skills.sh has no stable API),
  `--once` (arrives with a future watch mode), any composite
  health score, any authentication.
