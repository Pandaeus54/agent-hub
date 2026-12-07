"""Core commands for agent-hub: doctor, savings, llms.

These live in the core, not in any adapter. doctor checks the
environment and every registered adapter; savings totals the local
ledger; llms prints the llms.txt the core renders from the adapters.
"""

import os
import sys

from .errors import EXIT_GENERAL, EXIT_OK
from .ledger import DEFAULT_RATE, SavingsLedger
from .llms import render_llms_txt


def _check(name, ok, detail):
    return {"name": name, "ok": bool(ok), "detail": detail}


def run_doctor(ctx, adapters):
    """Check the environment. Exit 0 when everything is OK, else 1."""
    checks = []

    version = sys.version_info
    checks.append(_check(
        "python",
        version >= (3, 8),
        "Python %d.%d.%d" % (version.major, version.minor, version.micro),
    ))

    quota = ctx.http.refresh_quota()
    if quota is None:
        checks.append(_check(
            "api.github.com",
            False,
            "could not reach https://api.github.com/rate_limit",
        ))
    else:
        checks.append(_check(
            "api.github.com",
            True,
            "reachable; core quota remaining: %s, search remaining: %s"
            % (quota.get("core_remaining"), quota.get("search_remaining")),
        ))

    status = ctx.http.head("https://github.com/")
    checks.append(_check(
        "github.com",
        status is not None and 200 <= status < 400,
        "HEAD status: %s" % status if status is not None
        else "unreachable",
    ))

    for name in sorted(adapters):
        meta = adapters[name]["meta"]
        requires = meta.get("requires") or []
        if requires:
            detail = "requires: %s (checked by the adapter)" % ", ".join(
                requires)
        else:
            detail = "no requirements"
        checks.append(_check(
            "adapter:%s" % name,
            True,
            "%s v%s, %d command(s); %s"
            % (name, meta["version"], len(meta["commands"]), detail),
        ))

    home = ctx.home_dir
    writable = False
    try:
        os.makedirs(home, exist_ok=True)
        probe = os.path.join(home, ".write-test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
        writable = True
    except OSError:
        writable = False
    checks.append(_check(
        "home_dir",
        writable,
        "%s (cache + savings ledger)" % home,
    ))

    all_ok = all(check["ok"] for check in checks)
    return {
        "ok": all_ok,
        "checks": checks,
        "exit_code": EXIT_OK if all_ok else EXIT_GENERAL,
    }


def run_savings(ctx, rate=DEFAULT_RATE):
    """Total the local savings ledger."""
    ledger = SavingsLedger(os.path.join(ctx.home_dir, "savings.jsonl"))
    totals = ledger.totals(rate=rate)
    totals["ledger_path"] = os.path.join(ctx.home_dir, "savings.jsonl")
    totals["note"] = (
        "Tokens are estimated as bytes divided by 4. Dollars use the "
        "reference rate shown (default $3.00 per 1 million tokens); "
        "change it with --rate. Entries whose counterfactual could "
        "not be measured are counted as unknown, never as 0.")
    return totals


def run_llms(ctx, adapters):
    """Render llms.txt from the registered adapters (plain text)."""
    return render_llms_txt(adapters)
