"""Per-command context handed to adapter handlers.

Handlers receive a Ctx, never raw globals. Through it they get the
core HTTP fetcher (quota guard and cache included), a way to declare
savings for the ledger, and the hub home directory. They do not get
the ledger itself: recording is the core's job, after the output is
rendered and its real size is known.
"""

import sys


class Ctx:
    """Context for one adapter command invocation."""

    def __init__(self, http, home_dir, verbose=False):
        self.http = http
        self.home_dir = home_dir
        self.verbose = verbose
        self.savings = None  # {"counterfactual_tokens": int|None, "key": str}

    def log(self, message):
        if self.verbose:
            print("[agent-hub] " + message, file=sys.stderr)

    def set_savings(self, counterfactual_tokens, key):
        """Declare the savings counterfactual for this call.

        counterfactual_tokens is the token estimate of what the agent
        would have spent without the CLI, or None when it cannot be
        measured (the ledger then records "unknown"). key identifies
        the counted unit for the daily cap, e.g. "repo:torvalds/linux".
        """
        self.savings = {
            "counterfactual_tokens": counterfactual_tokens,
            "key": key,
        }
