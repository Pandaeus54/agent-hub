"""Adapter validation for the agent-hub core.

Implements the rules documented in plugin.schema.json. The standard
library has no JSON Schema validator, so the rules are checked by hand
here; the schema file stays the human-readable contract.

An adapter is a Python module at adapters/<name>/adapter.py that
exposes one dict named ADAPTER:

- name: string, ^[a-z0-9-]+$, unique across the hub.
- version: string, semver x.y.z.
- description: one sentence, non-empty string.
- requires: list of strings (resource names doctor can check without
  reading their contents). May be empty.
- commands: dict of command name to {summary, args, handler}.
  - summary: non-empty string.
  - args: list of {name, required, help} and optional choices/default.
  - handler: a callable taking (args, ctx) and returning a plain dict.

Adapters never print to stdout, never choose an exit code, never touch
the ledger directly, and never fetch over the network except through
the http object on ctx. The core enforces the first two by design
(handlers return data; the core wraps it); the rest are conventions
checked by review, not by code.
"""

import re

NAME_RE = re.compile(r"^[a-z0-9-]+$")
SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+$")
ARG_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")

CORE_COMMANDS = ("doctor", "savings", "llms")


def validate_adapter(adapter, source=""):
    """Return a list of error strings; empty means valid."""
    errors = []
    prefix = ("adapter %s: " % source) if source else ""

    if not isinstance(adapter, dict):
        return [prefix + "ADAPTER must be a dict"]

    name = adapter.get("name")
    if not isinstance(name, str) or not NAME_RE.match(name):
        errors.append(prefix + "name must match ^[a-z0-9-]+$")

    version = adapter.get("version")
    if not isinstance(version, str) or not SEMVER_RE.match(version):
        errors.append(prefix + "version must be semver x.y.z")

    description = adapter.get("description")
    if not isinstance(description, str) or not description.strip():
        errors.append(prefix + "description must be a non-empty string")

    requires = adapter.get("requires", [])
    if not isinstance(requires, list) or not all(
            isinstance(item, str) for item in requires):
        errors.append(prefix + "requires must be a list of strings")

    commands = adapter.get("commands")
    if not isinstance(commands, dict) or not commands:
        errors.append(prefix + "commands must be a non-empty dict")
        return errors

    for cmd_name, cmd in commands.items():
        where = prefix + "command %r: " % cmd_name
        if not isinstance(cmd_name, str) or not NAME_RE.match(cmd_name):
            errors.append(where + "command name must match ^[a-z0-9-]+$")
            continue
        if cmd_name in CORE_COMMANDS:
            errors.append(where + "command name shadows a core command")
        if not isinstance(cmd, dict):
            errors.append(where + "command must be a dict")
            continue
        summary = cmd.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            errors.append(where + "summary must be a non-empty string")
        args = cmd.get("args", [])
        if not isinstance(args, list):
            errors.append(where + "args must be a list")
            continue
        seen_args = set()
        for arg in args:
            if not isinstance(arg, dict):
                errors.append(where + "each arg must be a dict")
                continue
            arg_name = arg.get("name")
            if (not isinstance(arg_name, str)
                    or not ARG_NAME_RE.match(arg_name)):
                errors.append(where + "arg name must match ^[a-z][a-z0-9_]*$")
                continue
            if arg_name in seen_args:
                errors.append(where + "duplicate arg %r" % arg_name)
            seen_args.add(arg_name)
            if not isinstance(arg.get("required", False), bool):
                errors.append(where + "arg %r: required must be a bool"
                              % arg_name)
            if not isinstance(arg.get("help", ""), str):
                errors.append(where + "arg %r: help must be a string"
                              % arg_name)
            choices = arg.get("choices")
            if choices is not None and (
                    not isinstance(choices, list) or not choices
                    or not all(isinstance(c, str) for c in choices)):
                errors.append(where + "arg %r: choices must be a "
                              "non-empty list of strings" % arg_name)
        handler = cmd.get("handler")
        if not callable(handler):
            errors.append(where + "handler must be callable")

    return errors
