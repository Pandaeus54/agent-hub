"""llms.txt generation for the agent-hub core.

The core renders llms.txt from the registered adapters, so the file
always describes the hub as it actually is. The `llms` command prints
this text; the repository copy is generated with that command.
"""

from ._version import __version__


def render_llms_txt(adapters):
    """Build the llms.txt text for the currently registered adapters."""
    lines = []
    lines.append("# agent-hub")
    lines.append("")
    lines.append("agent-hub is an agent-native command line hub. It is "
                 "read-only: it only performs GET requests to public "
                 "endpoints. It never authenticates, never signs in, "
                 "never writes to any service, and never tracks users.")
    lines.append("")
    lines.append("Version: " + __version__)
    lines.append("")
    lines.append("## Usage")
    lines.append("")
    lines.append("Run `agent-hub <adapter> <command>` for a domain "
                 "command, or `agent-hub doctor`, `agent-hub savings`, "
                 "`agent-hub llms` for core commands.")
    lines.append("")
    lines.append("## Output contract")
    lines.append("")
    lines.append("Every command prints one JSON object to stdout:")
    lines.append("success: {\"ok\": true, \"data\": {...}}")
    lines.append("failure: {\"ok\": false, \"error\": {\"code\", "
                 "\"message\", \"suggestion\", \"details\"}}")
    lines.append("Logs and warnings go to stderr, never to stdout. "
                 "The `llms` command is the one exception: it prints "
                 "this plain-text document.")
    lines.append("")
    lines.append("Exit codes (sysexits): 0 success, 1 general failure, "
                 "2 misuse, 64 usage, 65 data or input, 69 unavailable, "
                 "74 I/O, 77 permission, 78 config.")
    lines.append("")
    lines.append("Global flags: --json (default), --table (human "
                 "table), --verbose (log to stderr), --timeout SECONDS "
                 "(default 30), --no-cache (skip the ETag cache). "
                 "There is no --once flag yet; every command is "
                 "one-shot by design.")
    lines.append("")
    lines.append("## Adapters")
    lines.append("")
    if not adapters:
        lines.append("No adapters registered.")
    for name in sorted(adapters):
        meta = adapters[name]["meta"]
        lines.append("### %s (v%s)" % (name, meta["version"]))
        lines.append("")
        lines.append(meta["description"])
        lines.append("")
        requires = meta.get("requires") or []
        if requires:
            lines.append("Requires: " + ", ".join(requires) + ".")
            lines.append("")
        for cmd_name in sorted(meta["commands"]):
            cmd = meta["commands"][cmd_name]
            lines.append("- `agent-hub %s %s`: %s"
                         % (name, cmd_name, cmd["summary"]))
            for arg in cmd.get("args", []):
                req = "required" if arg.get("required") else "optional"
                lines.append("  - %s (%s): %s"
                             % (arg["name"], req, arg.get("help", "")))
        lines.append("")
    lines.append("## Quota")
    lines.append("")
    lines.append("GitHub API calls without authentication share a 60 "
                 "requests per hour budget that is scarce and shared "
                 "with other traffic from the same egress. agent-hub "
                 "keeps an ETag cache, makes at most 4 API calls per "
                 "repo check, and checks /rate_limit before a batch. "
                 "A conditional request avoids re-downloading unchanged "
                 "data; whether a 304 response counts against the quota "
                 "cannot be guaranteed from every environment, so it "
                 "is never promised.")
    lines.append("")
    lines.append("## Savings")
    lines.append("")
    lines.append("The `savings` command totals the local ledger at "
                 "~/.agent-hub/savings.jsonl. The ledger stores tokens "
                 "only, estimated as bytes divided by 4 (stated as an "
                 "estimate, never a measurement). Dollars are computed "
                 "at read time from a reference rate, default $3.00 "
                 "per 1 million tokens, always printed next to the "
                 "dollar figure. When the counterfactual cannot be "
                 "measured, the entry is recorded as \"unknown\", "
                 "never as 0.")
    lines.append("")
    lines.append("## Privacy")
    lines.append("")
    lines.append("agent-hub performs GET requests to public endpoints "
                 "only. It stores no credentials, no secrets, and no "
                 "tracking data. Local files live under ~/.agent-hub/ "
                 "(ETag cache and the savings ledger).")
    lines.append("")
    return "\n".join(lines)
