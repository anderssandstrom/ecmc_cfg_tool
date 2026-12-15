"""Lossless local sequence documents and step-ID remapping."""
import json

ACTIONS = ("NOP", "Reset", "Power", "Home", "Move absolute", "Move relative",
           "Wait in position", "Set item", "Wait item", "Wait time", "Run sequence",
           "Position trigger", "Wait trigger done", "Time trigger", "Move velocity",
           "Halt", "Exit item", "Set encoder homed", "Branch item", "Goto step")
FIELDS = ("Enable", "Action", "Axis", "Position", "Velocity", "Acceleration",
          "Deceleration", "TimeoutMs", "Name", "Transition", "OnError", "Args")

def new_step(action):
    if not 0 <= action < len(ACTIONS):
        raise ValueError("Unknown action")
    return dict.fromkeys(FIELDS, 0) | {"Action": action, "Enable": 0, "Name": "", "Args": ""}

def validate(document):
    if document.get("version") != 1 or not isinstance(document.get("steps"), list):
        raise ValueError("Unsupported sequence document")
    ids = set()
    for step in document["steps"]:
        i = step["id"]
        if type(i) is not int or i < 0 or i in ids:
            raise ValueError("Invalid or duplicate step ID")
        ids.add(i)
        if not set(FIELDS).issubset(step):
            raise ValueError("Incomplete step")
        if type(step["Action"]) is not int or not 0 <= step["Action"] < len(ACTIONS):
            raise ValueError("Unknown action")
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
