"""Action-aware presentation of the existing sequence wire format.

Hidden fields and unknown Args tokens are preserved on ordinary edits.
Changing action deliberately starts with a clean action-specific payload.
"""
from .ecmc_sequence_model import ACTIONS, new_step, dumps
import math

AX = ("Axis", "Axis", "axis", "")
TO = ("TimeoutMs", "Timeout (ms)", "nonnegative", "")
WAIT = ("arg:wait", "Wait for completion", "bool", "1")
VEL = ("Velocity", "Velocity", "number", "")
ACC = ("Acceleration", "Acceleration", "nonnegative", "")
DEC = ("Deceleration", "Deceleration", "nonnegative", "")
POS = ("Position", "Target position", "number", "")
ITEM = ("arg:item", "Data item", "text", "")
VALUE = ("arg:value", "Value", "number", "0")
OP = ("arg:op", "Comparison", "op", "eq")
TRIG = ("arg:id", "Trigger ID", "trigger_id", "")
DEFAULTS = ("arg:defaults", "Use axis defaults", "bool", "0")
REVERSE = ("arg:reverse", "Reverse default velocity", "bool", "0")
PULSE = ("Deceleration", "Pulse duration (ms)", "nonnegative", "")
SCHEMA = {
    0: (),
    1: (AX, TO, WAIT),
    2: (AX, ("arg:enable", "Enable axis", "bool", "1"), TO, WAIT),
    3: (AX, ("arg:seq", "Homing procedure", "integer", "0"), POS,
        ("Velocity", "Velocity toward cam", "number", ""),
        ("Acceleration", "Velocity off cam", "number", ""),
        ("Deceleration", "Acceleration", "nonnegative", ""),
        ("arg:dec", "Deceleration", "nonnegative", ""), TO, WAIT),
    4: (AX, POS, DEFAULTS, VEL, ACC, DEC, TO, WAIT),
    5: (AX, ("Position", "Distance", "number", ""), DEFAULTS, VEL, ACC, DEC, TO, WAIT),
    6: (AX, TO),
    7: (ITEM, VALUE, TO),
    8: (ITEM, OP, VALUE, TO),
    9: (("TimeoutMs", "Duration (ms)", "nonnegative", ""),),
    10: (("Axis", "Child sequence", "sequence", ""), TO),
    11: (AX, TRIG, ITEM, ("Position", "Start position", "number", ""),
         ("Velocity", "Position interval", "number", ""),
         ("Acceleration", "End position", "number", ""), VALUE, PULSE),
    12: (TRIG, TO),
    13: (TRIG, ITEM, ("Position", "Delay (ms)", "nonnegative", ""),
         ("Velocity", "Period (ms)", "positive", ""),
         ("Acceleration", "Pulse count (-1 = continuous)", "pulse_count", ""), VALUE, PULSE),
    14: (AX, DEFAULTS, REVERSE, VEL, ACC, DEC, ("arg:wait", "Wait for target velocity", "bool", "0"),
         ("arg:tol", "Velocity tolerance", "nonnegative", "0"), TO),
    15: (AX, TO, WAIT),
    16: (ITEM, OP, VALUE, TO),
    17: (AX, ("Position", "Encoder homed", "bool", "")),
    18: (ITEM, OP, VALUE, ("arg:true_step", "True step", "target", ""),
         ("arg:false_step", "False step (optional)", "optional_target", "")),
    19: (("arg:target", "Target step", "target", ""),),
    20: (("arg:profile", "PVT profile", "profile", ""), TO, WAIT),
    21: (("Position", "Start (ms)", "nonnegative", ""),
         ("Velocity", "Period (ms)", "positive", ""),
         ("Acceleration", "Pulse count", "positive_int", ""), ("Deceleration", "Pulse duration (ms)", "positive", "")),
    22: (TO,),
    23: (TO,),
    24: (TO,),
}
ALIASES = {"true_step": ("true",), "false_step": ("false",)}
COMMON = (("Name", "Name (optional)", "text", ""), ("Enable", "Step enabled", "bool", ""))


def arg_value(step, key, default=""):
    keys = (key,) + ALIASES.get(key, ())
    for name in keys:
        for token in step["Args"].split(";"):
            k, sep, value = token.partition("=")
            if sep and k == name:
                return value
    return default


def field_value(step, field):
    key, label, kind, default = field
    if not key.startswith("arg:"):
        return step[key]
    if key == "arg:dec" and step["Action"] == 3:
        default = str(step["Deceleration"])
    return arg_value(step, key[4:], default)


def edit_field(step, field, value):
    key, label, kind, default = field
    row = dict(step)
    if kind == "bool":
        value = int(value)
    elif kind == "pulse_count":
        value = float(value)
        if not math.isfinite(value) or not value.is_integer() or not (value == -1 or 1 <= value <= 2147483647):
            raise ValueError("Pulse count must be -1 or a positive integer")
        value = int(value)
    elif kind == "trigger_id":
        value = int(value)
        if not 0 <= value <= 2147483647:
            raise ValueError("Trigger ID must be a nonnegative integer")
    elif kind == "profile":
        if str(value).strip() == "":
            value = ""
        else:
            value = int(value)
            if not 0 <= value <= 31:
                raise ValueError("Profile ID must be 0–31")
    elif kind in ("integer", "axis", "sequence", "target", "optional_target", "positive_int"):
        if kind == "optional_target" and str(value).strip() == "":
            value = ""
        else:
            value = int(value)
            if kind in ("axis", "sequence", "target", "optional_target") and value < 0:
                raise ValueError(label + " must be nonnegative")
            if kind == "positive_int" and value <= 0:
                raise ValueError(label + " must be positive")
    elif kind in ("number", "nonnegative", "positive"):
        value = float(value)
        if not math.isfinite(value) or (kind == "nonnegative" and value < 0) or (kind == "positive" and value <= 0):
            raise ValueError("Invalid " + label)
    if key.startswith("arg:"):
        name = key[4:]
        if ";" in str(value) or "\\x00" in str(value):
            raise ValueError("Invalid argument value")
        keys = (name,) + ALIASES.get(name, ())
        tokens = [t for t in row["Args"].split(";") if t and t.partition("=")[0] not in keys]
        if value != "":
            tokens.append(name + "=" + str(value))
        row["Args"] = ";".join(tokens)
    else:
        row[key] = value
    dumps([row])
    return row


def change_action(step, action):
    return dict(new_step(action), id=step["id"], Name=step["Name"], Enable=step["Enable"])


def step_summary(step, axes=None):
    action = step["Action"]
    axis = (axes or {}).get(str(step["Axis"]), str(step["Axis"]))
    if action in (4, 5):
        return f"{ACTIONS[action]} {axis}: {step['Position']:g}"
    if action == 9:
        return f"Wait {step['TimeoutMs']:g} ms"
    if action in (11, 13, 12):
        return f"{ACTIONS[action]} {arg_value(step, 'id', '?')}"
    if action == 14:
        if arg_value(step, "defaults") == "1":
            direction = " (reverse)" if arg_value(step, "reverse") == "1" else ""
            return f"Move {axis} at axis default{direction}"
        return f"Move {axis} at {step['Velocity']:g}"
    if action in (7, 8, 16, 18):
        return f"{ACTIONS[action]} {arg_value(step, 'item')}"
    if action == 20:
        profile = arg_value(step, "profile")
        return "Move PVT " + (f"profile {profile}" if profile else "(asyn)")
    if action == 19:
        return f"Goto step {arg_value(step, 'target')}"
    return ACTIONS[action]


def target_caption(step, axes=None):
    """Names are presentation only; stable numeric references remain on wire."""
    return step["Name"].strip() or step_summary(step, axes)


def named_target(rows, value, axes=None):
    try:
        slot = int(value)
    except (TypeError, ValueError):
        return str(value) or "Not selected"
    for row in rows:
        if row["id"] == slot:
            return target_caption(row, axes)
    return f"Missing step {slot}"
