"""Read-only control-flow projection of the exact displayed sequence."""
from .ecmc_sequence_fields import arg_value


def flow_edges(rows):
    """Return (source, destination, label, valid) edges; None means completion."""
    enabled = [row for row in rows if row["Enable"]]
    ids = {row["id"] for row in enabled}
    edges = []
    for i, row in enumerate(enabled):
        slot = row["id"]
        following = enabled[i + 1]["id"] if i + 1 < len(enabled) else None
        def target(key, optional=False):
            value = arg_value(row, key, "")
            if optional and value in ("", "-1"):
                return following, True
            try:
                dest = int(value)
            except (ValueError, TypeError):
                return value or "?", False
            return dest, dest in ids
        action = row["Action"]
        if action == 19:
            dest, valid = target("target")
            edges.append((slot, dest, "Goto", valid))
        elif action == 18:
            for key, label, optional in (("true_step", "True", False),
                                         ("false_step", "False", True)):
                dest, valid = target(key, optional)
                edges.append((slot, dest, label, valid))
        elif action == 16:
            edges.extend(((slot, None, "True / exit", True),
                          (slot, following, "False", True)))
        else:
            edges.append((slot, following, "", True))
    return edges
