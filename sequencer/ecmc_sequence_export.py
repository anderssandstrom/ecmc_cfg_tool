"""Generate startup definitions without changing or starting an IOC."""
import re
from .ecmc_sequence_model import ACTIONS, validate_execution_order

def startup_commands(steps, sequence_id, capacity, record_prefix=None):
    """Export a newly created sequence, preserving numeric fields and targets.

    The legacy text command requires nonempty name/transition/onError fields.
    Empty metadata is replaced with the conventional action/Done/Abort labels.
    """
    if type(sequence_id) is not int or sequence_id < 0:
        raise ValueError("Invalid sequence ID")
    if type(capacity) is not int or not 1 <= capacity <= 256:
        raise ValueError("Invalid sequence capacity")
    validate_execution_order(steps, capacity)
    record_prefix = record_prefix if record_prefix is not None else f"Seq{sequence_id}-"
    if not re.fullmatch(r"[A-Za-z0-9_:.+-]+", record_prefix):
        raise ValueError("Unsupported record prefix")
    lines = ["# Define before application mode; replace any existing definition of this ID.",
             "# No automatic compile, arm or start.",
             '${SCRIPTEXEC} ${ecmccfg_DIR}addMotionSequence.cmd, '
             f'"SEQ_ID={sequence_id},MAX_STEPS={capacity},DB_PREFIX=$(IOC):,RECORD_PREFIX={record_prefix}"']
    for row in steps:
        ident = f"{sequence_id},{row['id']}"
        nums = ",".join(str(row[key]) for key in
                        ("Enable", "Action", "Axis", "Position", "Velocity",
                         "Acceleration", "Deceleration", "TimeoutMs"))
        lines.append(f'ecmcConfigOrDie "Cfg.SetMotionSeqStep({ident},{nums})"')
        fields = [row["Name"] or ACTIONS[row["Action"]],
                  row["Transition"] or "Done", row["OnError"] or "Abort"]
        if row["Args"]:
            fields.append(row["Args"])
        for index, value in enumerate(fields):
            # The current C parser uses comma-delimited sscanf and ')' for
            # the last field. Reject ambiguous shell/macro characters too.
            if any(ord(c) < 32 or ord(c) > 126 or c in '"\\$()' for c in value) or (
                    index < 3 and "," in value):
                raise ValueError(f"Step {row['id']}: text cannot be represented safely in startup commands")
        lines.append(f'ecmcConfigOrDie "Cfg.SetMotionSeqStepText({ident},{",".join(fields)})"')
    return "\n".join(lines) + "\n"
