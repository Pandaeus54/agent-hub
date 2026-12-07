"""Adapter discovery for the agent-hub core.

At startup the core scans adapters/*/adapter.py (plus any extra
directories named by the AGENT_HUB_ADAPTERS_DIR environment variable,
colon-separated), imports each module, and validates its ADAPTER dict
against the rules in schema.py (the same rules plugin.schema.json
documents).

An invalid adapter is skipped with a warning on stderr; the core
never crashes because one adapter is broken. Commands live under the
adapter namespace (<adapter> <command>), so two adapters may both
offer a "check" command; no adapter may name a command after a core
command (doctor, savings, llms).
"""

import importlib.util
import os

from .schema import validate_adapter


def _load_module(path, module_name):
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError("cannot load %s" % path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def discover_adapters(adapters_dir, extra_dirs=None):
    """Return (adapters, warnings).

    adapters maps adapter name to {"meta": ADAPTER dict,
    "module": module, "path": str}. warnings is a list of strings
    for adapters that were skipped.
    """
    adapters = {}
    warnings = []

    search_dirs = [adapters_dir]
    for extra in extra_dirs or []:
        if extra and extra not in search_dirs:
            search_dirs.append(extra)

    for base in search_dirs:
        if not base or not os.path.isdir(base):
            continue
        for entry in sorted(os.listdir(base)):
            adapter_path = os.path.join(base, entry, "adapter.py")
            if not os.path.isfile(adapter_path):
                continue
            source = "%s/%s" % (base, entry)
            try:
                module = _load_module(
                    adapter_path, "agent_hub_adapter_%s" % entry)
            except Exception as err:  # noqa: BLE001 - any import failure
                warnings.append("adapter %s: failed to import (%s)"
                                % (source, err))
                continue
            adapter = getattr(module, "ADAPTER", None)
            errors = validate_adapter(adapter, source)
            if errors:
                warnings.extend(errors)
                continue
            name = adapter["name"]
            if name in adapters:
                warnings.append(
                    "adapter %s: duplicate adapter name %r, skipped"
                    % (source, name))
                continue
            # Command names live under the adapter namespace
            # (<adapter> <command>), so two adapters may both offer a
            # "check" command. Uniqueness is per full path, which the
            # unique adapter name already guarantees. Shadowing a core
            # command is rejected earlier, in schema validation.
            adapters[name] = {
                "meta": adapter,
                "module": module,
                "path": adapter_path,
            }
    return adapters, warnings
