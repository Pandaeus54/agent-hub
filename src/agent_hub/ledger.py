"""Savings ledger for the agent-hub core.

Follows the honesty pattern from gortex, as designed in
SPIKE-RESULT.md section 3.5:

- The ledger stores tokens only, never dollars. Dollars are computed
  at read time from a reference rate that is always printed next to
  the dollar figure.
- A token is estimated as one byte divided by 4. That estimator is
  stated everywhere it is used; it is an estimate, not a measurement.
- The counterfactual is what the agent would have spent without the
  CLI. When it cannot be measured, the entry is recorded as
  "unknown", never as 0 and never as an inflated number.
- Caps: one entry per (command, key) per UTC day (first one wins),
  and at most 50 counted entries per day. Calls past a cap still
  run; they are simply not counted in the savings.
- Storage is a local append-only JSONL file. It never stores secrets.
"""

import datetime
import json
import os

DEFAULT_RATE = 3.0  # USD per 1 million tokens, reference rate
MAX_COUNTED_PER_DAY = 50
TOKEN_BYTES = 4


def estimate_tokens(byte_count):
    """Byte/4 token estimate. Stated as an estimate, never a measurement."""
    if byte_count is None:
        return None
    return max(0, int(byte_count // TOKEN_BYTES))


class SavingsLedger:
    """Append-only JSONL ledger of measured savings."""

    def __init__(self, path, today=None):
        self.path = path
        self.today = today or datetime.datetime.now(
            datetime.timezone.utc).strftime("%Y-%m-%d")

    def _read_entries(self):
        entries = []
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entries.append(json.loads(line))
                    except ValueError:
                        continue
        except OSError:
            pass
        return entries

    def record(self, command, key, counterfactual_tokens=None,
               output_tokens=None):
        """Record one call.

        Returns "counted" when the entry was written with a measured
        saving, "unknown" when the counterfactual could not be measured
        (the entry is still written, with tokens_saved null), and
        "capped" when a cap already covers this (command, key) today
        (nothing is written; the call itself still ran).
        """
        entries = self._read_entries()
        today_entries = [e for e in entries if e.get("date") == self.today]
        counted_today = [e for e in today_entries
                         if e.get("status") == "counted"]
        if len(counted_today) >= MAX_COUNTED_PER_DAY:
            return "capped"
        # One entry per (command, key) per day, first one wins. This
        # covers counted and unknown alike: without it, a repo whose
        # counterfactual cannot be measured would fill the ledger with
        # one "unknown" row per check. The 50/day cap above still
        # bounds counted entries.
        for entry in today_entries:
            if (entry.get("command") == command
                    and entry.get("key") == key):
                return "capped"

        if counterfactual_tokens is None:
            status = "unknown"
            saved = None
        else:
            status = "counted"
            saved = max(0, counterfactual_tokens - (output_tokens or 0))

        entry = {
            "ts": datetime.datetime.now(
                datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "date": self.today,
            "command": command,
            "key": key,
            "status": status,
            "counterfactual_tokens": counterfactual_tokens,
            "output_tokens": output_tokens,
            "tokens_saved": saved,
        }
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry) + "\n")
        except OSError:
            return "capped"
        return status

    def totals(self, rate=DEFAULT_RATE):
        """Aggregate the ledger. Dollars use the given reference rate."""
        entries = self._read_entries()
        counted = [e for e in entries if e.get("status") == "counted"]
        unknown = [e for e in entries if e.get("status") == "unknown"]
        tokens_saved = sum(e.get("tokens_saved") or 0 for e in counted)
        by_command = {}
        for entry in counted:
            name = entry.get("command", "?")
            by_command[name] = by_command.get(name, 0) + (
                entry.get("tokens_saved") or 0)
        return {
            "calls": len(entries),
            "calls_counted": len(counted),
            "calls_unknown": len(unknown),
            "tokens_saved": tokens_saved,
            "tokens_saved_by_command": by_command,
            "usd_saved": round(tokens_saved / 1000000.0 * rate, 4),
            "rate_usd_per_million_tokens": rate,
            "caps": {
                "max_counted_per_day": MAX_COUNTED_PER_DAY,
                "max_counted_per_command_key_per_day": 1,
            },
        }
