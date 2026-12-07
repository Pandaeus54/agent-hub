"""Human-readable table rendering for --table mode.

JSON is the default (and the agent contract). --table renders the same
data as plain text for a human at a terminal. Nothing here is used for
the JSON envelope.
"""


def _stringify(value):
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    if isinstance(value, dict):
        return ", ".join("%s=%s" % (key, val)
                         for key, val in value.items())
    return str(value)


def render_table(data, title=None):
    """Render a dict or a list of dicts as plain text."""
    lines = []
    if title:
        lines.append(title)
        lines.append("-" * len(title))
    if isinstance(data, dict):
        width = max((len(str(key)) for key in data), default=0)
        for key in sorted(data):
            lines.append("%-*s  %s" % (width, key, _stringify(data[key])))
        return "\n".join(lines) + "\n"
    if isinstance(data, list):
        if not data:
            return "(empty)\n"
        if all(isinstance(row, dict) for row in data):
            columns = []
            for row in data:
                for key in row:
                    if key not in columns:
                        columns.append(key)
            widths = {col: len(col) for col in columns}
            for row in data:
                for col in columns:
                    widths[col] = max(widths[col],
                                      len(_stringify(row.get(col))))
            header = "  ".join("%-*s" % (widths[col], col)
                               for col in columns)
            lines.append(header)
            lines.append("  ".join("-" * widths[col] for col in columns))
            for row in data:
                lines.append("  ".join(
                    "%-*s" % (widths[col], _stringify(row.get(col)))
                    for col in columns))
            return "\n".join(lines) + "\n"
        for item in data:
            lines.append("- " + _stringify(item))
        return "\n".join(lines) + "\n"
    return _stringify(data) + "\n"
