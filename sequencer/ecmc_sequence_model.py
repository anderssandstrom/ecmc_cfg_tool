"""Lossless local sequence documents and step-ID remapping."""
import json
import math

ACTIONS = ("NOP", "Reset", "Power", "Home", "Move absolute", "Move relative",
           "Wait in position", "Set item", "Wait item", "Wait time", "Run sequence",
           "Arm position trigger", "Wait trigger done", "Arm time trigger", "Move velocity",
           "Halt", "Exit item", "Set encoder homed", "Branch item", "Goto step", "Move PVT", "Arm PVT trigger",
           "Wait PVT done", "Wait PVT trigger done", "Abort PVT")
FIELDS = ("Enable", "Action", "Axis", "Position", "Velocity", "Acceleration",
          "Deceleration", "TimeoutMs", "Name", "Transition", "OnError", "Args")

TEXT_FIELDS = ("Name", "Transition", "OnError", "Args")
INT_FIELDS = ("Enable", "Action", "Axis")


def new_step(action):
    if not 0 <= action < len(ACTIONS):
        raise ValueError("Unknown action")
    row = dict.fromkeys(FIELDS, 0) | {"Action": action, "Enable": 0, "Axis": -1, **dict.fromkeys(TEXT_FIELDS, "")}
    if action in (11, 13):
        row["Args"] = "id=0;value=0"
    elif action == 12:
        row["Args"] = "id=0"
    return row

def validate(document):
    if not isinstance(document, dict) or document.get("version") != 1 or not isinstance(document.get("steps"), list):
        raise ValueError("Unsupported sequence document")
    ids = set()
    for step in document["steps"]:
        if not isinstance(step, dict) or "id" not in step:
            raise ValueError("Invalid step")
        i = step["id"]
        if type(i) is not int or i < 0 or i in ids:
            raise ValueError("Invalid or duplicate step ID")
        ids.add(i)
        if not set(FIELDS).issubset(step):
            raise ValueError("Incomplete step")
        if type(step["Action"]) is not int or not 0 <= step["Action"] < len(ACTIONS):
            raise ValueError("Unknown action")
        for field in TEXT_FIELDS:
            if not isinstance(step[field], str) or "\x00" in step[field] or len(step[field].encode("utf-8")) > 127:
                raise ValueError(f"Invalid text field {field}")
        for field in INT_FIELDS:
            if type(step[field]) is not int or not -(2**31) <= step[field] < 2**31:
                raise ValueError(f"Invalid integer {field}")
        if step["Enable"] not in (0, 1):
            raise ValueError("Invalid enable flag")
        for field in set(FIELDS) - set(TEXT_FIELDS) - set(INT_FIELDS):
            if type(step[field]) not in (int, float) or not math.isfinite(step[field]):
                raise ValueError(f"Invalid number {field}")
    return document

def dumps(steps):
    # JSON is also valid YAML 1.2; avoid an extra dependency for saving.
    return json.dumps(validate({"version": 1, "steps": steps}), indent=2, allow_nan=False) + "\n"

def loads(text):
    try:
        document = json.loads(text)
    except json.JSONDecodeError:
        import yaml
        document = yaml.safe_load(text)
    return validate(document)["steps"]


def remap_order(steps, capacity):
    """Map displayed order to sorted occupied slots, preserving sparse IDs."""
    validate({"version": 1, "steps": steps})
    slots = sorted(s["id"] for s in steps)
    if any(i >= capacity for i in slots):
        raise ValueError("Step exceeds IOC capacity")
    mapping = {s["id"]: i for s, i in zip(steps, slots)}
    enabled = {s["id"] for s in steps if s["Enable"]}
    result = []
    for step in steps:
        row = dict(step, id=mapping[step["id"]])
        if step["Action"] in (18, 19):
            keys = {"target"} if step["Action"] == 19 else {"true_step", "false_step", "true", "false"}
            tokens = []
            for token in step["Args"].split(";"):
                key, sep, value = token.partition("=")
                if sep and key in keys:
                    target = int(value)
                    if target >= 0:
                        if target not in mapping or (step["Enable"] and target not in enabled):
                            raise ValueError(f"Step {step['id']} targets missing or disabled step {target}")
                        value = str(mapping[target])
                    token = key + "=" + value
                tokens.append(token)
            row["Args"] = ";".join(tokens)
        result.append(row)
    validate({"version": 1, "steps": result})
    return result


def rename_step_id(steps, old_id, new_id, capacity=256):
    """Rename a slot and its incoming references; return steps in ID order."""
    validate({"version": 1, "steps": steps})
    ids = {s["id"] for s in steps}
    if old_id not in ids:
        raise ValueError("Unknown step ID")
    if type(new_id) is not int or not 0 <= new_id < capacity:
        raise ValueError(f"Step ID must be between 0 and {capacity - 1}")
    if new_id == old_id:
        return steps
    if new_id in ids:
        raise ValueError(f"Step ID {new_id} already exists")
    result = []
    for step in steps:
        row = dict(step, id=new_id if step["id"] == old_id else step["id"])
        keys = ({ "target" } if row["Action"] == 19 else
                {"true_step", "false_step", "true", "false"} if row["Action"] == 18 else set())
        tokens = []
        for token in row["Args"].split(";"):
            key, sep, value = token.partition("=")
            if sep and key in keys:
                try:
                    if int(value) == old_id:
                        token = key + "=" + str(new_id)
                except ValueError:
                    pass  # Preserve incomplete draft arguments.
            tokens.append(token)
        row["Args"] = ";".join(tokens)
        result.append(row)
    validate({"version": 1, "steps": result})
    return sorted(result, key=lambda row: row["id"])


def validate_execution_order(steps, capacity=256):
    """Validate the exact displayed configuration without rewriting any IDs."""
    validate({"version": 1, "steps": steps})
    ids = [row["id"] for row in steps]
    if ids != sorted(ids):
        raise ValueError("Step IDs must be in ascending execution order")
    if any(i >= capacity for i in ids):
        raise ValueError("Step exceeds IOC capacity")
    enabled = {row["id"] for row in steps if row["Enable"]}
    for row in steps:
        if not row["Enable"] or row["Action"] not in (18, 19):
            continue
        args = {}
        for token in row["Args"].split(";"):
            key, sep, value = token.partition("=")
            if sep and key in ("target", "true_step", "false_step", "true", "false"):
                if key in args:
                    raise ValueError(f"Step {row['id']} has duplicate target argument {key}")
                args[key] = value
        required = ("target",) if row["Action"] == 19 else ("true_step", "true")
        if not any(key in args and args[key] != "" for key in required):
            raise ValueError(f"Step {row['id']} is missing its branch/goto target")
        if row["Action"] == 18:
            for canonical, alias in (("true_step", "true"), ("false_step", "false")):
                if canonical in args and alias in args and args[canonical] != args[alias]:
                    raise ValueError(f"Step {row['id']} has conflicting branch targets")
        for key, value in args.items():
            try:
                target = int(value)
            except ValueError:
                raise ValueError(f"Step {row['id']} has invalid target {value!r}") from None
            if key in ("false_step", "false") and row["Action"] == 18 and target == -1:
                continue
            if target not in enabled:
                raise ValueError(f"Step {row['id']} targets missing or disabled step {target}")
    return steps


def incoming_references(steps, step_id):
    """Include disabled steps so a deleted ID cannot silently be reused."""
    references = []
    for row in steps:
        if row["id"] == step_id or row["Action"] not in (18, 19):
            continue
        keys = {"target"} if row["Action"] == 19 else {"true_step", "false_step", "true", "false"}
        for token in row["Args"].split(";"):
            key, sep, value = token.partition("=")
            if sep and key in keys:
                try:
                    if int(value) == step_id:
                        references.append(row["id"])
                        break
                except ValueError:
                    pass
    return references


def insert_if_else(steps, index, capacity=256):
    """Insert a safe, explicit branch skeleton using ordinary ECMC steps.

    Both paths are NOP placeholders. The condition is intentionally incomplete
    until the user selects a data item. No motion is generated automatically.
    """
    if not 0 <= index <= len(steps):
        raise ValueError("Invalid insertion position")
    validate({"version": 1, "steps": steps})
    used = {row["id"] for row in steps}
    free = [i for i in range(capacity) if i not in used
            and not incoming_references(steps, i)]
    if len(free) < 5:
        raise ValueError("If/Else requires five free step slots")
    # Prefer new slots above the existing range, preserving IDs on append.
    free.sort(key=lambda i: (i <= max(used, default=-1), i))
    cond, yes, jump, no, end = free[:5]
    prefix = "If"
    names = {row["Name"] for row in steps}
    n = 1
    while any(f"{prefix} {n}{suffix}" in names
              for suffix in ("", " - Then", " - Skip else", " - Else", " - End")):
        n += 1
    prefix += f" {n}"
    block = [
        dict(new_step(18), id=cond, Enable=1, Name=prefix,
             Args=f"op=eq;value=0;true_step={yes};false_step={no}"),
        dict(new_step(0), id=yes, Enable=1, Name=prefix+" - Then"),
        dict(new_step(19), id=jump, Enable=1, Name=prefix+" - Skip else", Args=f"target={end}"),
        dict(new_step(0), id=no, Enable=1, Name=prefix+" - Else"),
        dict(new_step(0), id=end, Enable=1, Name=prefix+" - End"),
    ]
    return remap_order(steps[:index] + block + steps[index:], capacity)
