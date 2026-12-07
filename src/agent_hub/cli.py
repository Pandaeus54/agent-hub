"""agent-hub command line interface: parsing, routing, envelope.

The core owns argument parsing, adapter routing, the JSON envelope,
exit codes, and the savings ledger. Adapters own only their domain
logic. See SPIKE-RESULT.md sections 4 and 5.
"""

import argparse
import json
import os
import sys

from . import corecmds
from .context import Ctx
from .discovery import discover_adapters
from .errors import (EXIT_MISUSE, EXIT_OK, EXIT_USAGE, AdapterError,
                     HubError)
from .http_core import HttpCore
from .ledger import DEFAULT_RATE, SavingsLedger, estimate_tokens
from .tablefmt import render_table
from ._version import __version__


def _home_dir():
    return os.environ.get("AGENT_HUB_HOME") or os.path.expanduser(
        "~/.agent-hub")


def _adapters_dir():
    return os.path.join(os.path.dirname(__file__), "adapters")


def _extra_adapter_dirs():
    raw = os.environ.get("AGENT_HUB_ADAPTERS_DIR", "")
    return [part for part in raw.split(os.pathsep) if part]


def _global_flags(parser):
    """Global flags, shared by the top parser and every subparser.

    Defaults are SUPPRESS so a flag given at the top level is not
    clobbered by a subparser that does not mention it.
    """
    parser.add_argument("--json", dest="format", action="store_const",
                        const="json", default=argparse.SUPPRESS,
                        help="Output JSON (default).")
    parser.add_argument("--table", dest="format", action="store_const",
                        const="table", default=argparse.SUPPRESS,
                        help="Output a human-readable table.")
    parser.add_argument("--verbose", action="store_true",
                        default=argparse.SUPPRESS,
                        help="Log progress to stderr.")
    parser.add_argument("--timeout", type=float, default=argparse.SUPPRESS,
                        help="HTTP timeout in seconds (default 30).")
    parser.add_argument("--no-cache", action="store_true",
                        default=argparse.SUPPRESS,
                        help="Skip the ETag cache.")


def _add_adapter_arg(parser, arg):
    name = arg["name"]
    help_text = arg.get("help", "")
    choices = arg.get("choices")
    if arg.get("required"):
        parser.add_argument(name, help=help_text)
    else:
        kwargs = {"help": help_text, "default": argparse.SUPPRESS}
        if choices:
            kwargs["choices"] = choices
        parser.add_argument("--" + name, dest=name, **kwargs)


def build_parser(adapters):
    """Build the argument parser from the registered adapters."""
    parent = argparse.ArgumentParser(add_help=False)
    _global_flags(parent)

    parser = argparse.ArgumentParser(
        prog="agent-hub",
        parents=[parent],
        description="Agent-native command line hub (read-only, "
                    "no authentication).",
        epilog="Run `agent-hub llms` for the full llms.txt. "
               "There is no --once flag yet; every command is one-shot.",
    )
    parser.add_argument("--version", action="version",
                        version="agent-hub " + __version__)
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    doctor = sub.add_parser("doctor", parents=[parent],
                            help="Check the environment and adapters.")
    savings = sub.add_parser("savings", parents=[parent],
                             help="Total the local savings ledger.")
    savings.add_argument("--rate", type=float, default=DEFAULT_RATE,
                         help="Reference USD rate per 1 million tokens "
                              "(default %(default)s).")
    sub.add_parser("llms", parents=[parent],
                   help="Print llms.txt (plain text).")

    for name in sorted(adapters):
        meta = adapters[name]["meta"]
        namespace = sub.add_parser(name, parents=[parent],
                                   help=meta["description"])
        ns_sub = namespace.add_subparsers(dest="adapter_command",
                                          metavar="COMMAND")
        for cmd_name in sorted(meta["commands"]):
            cmd = meta["commands"][cmd_name]
            cmd_parser = ns_sub.add_parser(cmd_name, parents=[parent],
                                           help=cmd["summary"])
            for arg in cmd.get("args", []):
                _add_adapter_arg(cmd_parser, arg)
    return parser


def _emit_ok(data, fmt, ok=True):
    """Render a successful result. Returns the emitted bytes."""
    if fmt == "table":
        text = render_table(data)
    else:
        text = json.dumps({"ok": ok, "data": data}, indent=2,
                          ensure_ascii=False) + "\n"
    sys.stdout.write(text)
    return text.encode("utf-8")


def _emit_error(err):
    """Render an error envelope to stdout plus one line to stderr."""
    payload = {
        "ok": False,
        "error": {
            "code": err.code,
            "message": err.message,
            "suggestion": err.suggestion,
            "details": err.details,
        },
    }
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False)
                     + "\n")
    print("agent-hub: %s: %s" % (err.code, err.message), file=sys.stderr)
    return err.exit_code


def _resolve_args(cmd_meta, namespace):
    """Resolve adapter command args, applying declaration defaults."""
    resolved = {}
    for arg in cmd_meta.get("args", []):
        value = getattr(namespace, arg["name"], None)
        if value is None:
            value = arg.get("default")
        resolved[arg["name"]] = value
    return resolved


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        return _run(argv)
    except BrokenPipeError:
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
        except OSError:
            pass
        return EXIT_OK
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


def _run(argv):
    home = _home_dir()
    adapters, warnings = discover_adapters(_adapters_dir(),
                                           _extra_adapter_dirs())
    for warning in warnings:
        print("warning: " + warning, file=sys.stderr)
    parser = build_parser(adapters)
    args = parser.parse_args(argv)

    fmt = getattr(args, "format", "json")
    verbose = getattr(args, "verbose", False)
    timeout = getattr(args, "timeout", 30)
    no_cache = getattr(args, "no_cache", False)

    http = HttpCore(home, timeout=timeout, verbose=verbose,
                    no_cache=no_cache)
    ctx = Ctx(http, home, verbose=verbose)
    ledger = SavingsLedger(os.path.join(home, "savings.jsonl"))

    if not getattr(args, "command", None):
        parser.print_help(sys.stderr)
        return EXIT_USAGE

    if args.command == "doctor":
        try:
            data = corecmds.run_doctor(ctx, adapters)
        except (HubError, AdapterError) as err:
            return _emit_error(err)
        _emit_ok(data, fmt, ok=data["ok"])
        return data["exit_code"]

    if args.command == "savings":
        try:
            data = corecmds.run_savings(ctx, rate=args.rate)
        except (HubError, AdapterError) as err:
            return _emit_error(err)
        _emit_ok(data, fmt)
        return EXIT_OK

    if args.command == "llms":
        # Documented exception to the JSON envelope: llms.txt is a
        # plain-text document, meant to be read as-is or redirected
        # to a file (agent-hub llms > llms.txt).
        sys.stdout.write(corecmds.run_llms(ctx, adapters))
        return EXIT_OK

    if args.command in adapters:
        meta = adapters[args.command]["meta"]
        cmd_name = getattr(args, "adapter_command", None)
        if cmd_name is None or cmd_name not in meta["commands"]:
            print("agent-hub %s: a command is required (available: %s)"
                  % (args.command, ", ".join(sorted(meta["commands"]))),
                  file=sys.stderr)
            return EXIT_USAGE
        cmd_meta = meta["commands"][cmd_name]
        cmd_args = _resolve_args(cmd_meta, args)
        try:
            data = cmd_meta["handler"](cmd_args, ctx)
        except AdapterError as err:
            return _emit_error(err)
        except HubError as err:
            return _emit_error(err)
        out_bytes = _emit_ok(data, fmt)
        if ctx.savings:
            ledger.record(
                "%s %s" % (args.command, cmd_name),
                ctx.savings["key"],
                counterfactual_tokens=ctx.savings.get(
                    "counterfactual_tokens"),
                output_tokens=estimate_tokens(len(out_bytes)),
            )
        return EXIT_OK

    # Unreachable: argparse rejects unknown commands with exit 2.
    print("agent-hub: unknown command %r" % args.command, file=sys.stderr)
    return EXIT_MISUSE
