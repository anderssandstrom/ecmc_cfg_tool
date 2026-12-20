"""Action help based on ECMC motion sequence RT semantics."""
from .ecmc_sequence_fields import arg_value

ACTION_HELP = {
    0: "Does nothing; immediately continues to the next enabled step.",
    1: "Resets the selected axis error state. Normally waits for reset completion; uncheck Wait for completion to continue after issuing the command.",
    2: "Enables or disables the selected axis. Normally waits until its actual power status matches the requested state.",
    3: "Starts the selected homing procedure. Normally waits for homing to complete; if waiting is disabled, continues after issuing the command.",
    4: "Moves to an absolute position in axis engineering units. Normally waits for motion completion; if waiting is disabled, the axis can still be moving during the next step.",
    5: "Moves by a relative distance in axis engineering units. Normally waits for motion completion; if waiting is disabled, the axis can still be moving during the next step.",
    6: "Waits until the selected axis satisfies its in-position condition. Does not issue a move or stop command.",
    7: "Writes a value to a writable scalar ECMC data item and continues after the write succeeds.",
    8: "Repeatedly reads a scalar ECMC data item and waits until the selected comparison is true.",
    9: "Waits for the specified duration in milliseconds. Does not stop ongoing motion or triggers.",
    10: "Starts the selected child sequence and waits until it finishes. A child error or stop fails this step.",
    11: "Arms a position-based trigger and immediately continues. Pulses are generated as actual axis position crosses trigger positions. Use Wait trigger done with the same ID to wait for all pulses.",
    12: "Waits until the armed trigger with the selected ID has fired all requested pulses and the final pulse has ended. Does not arm a trigger itself.",
    13: "Arms a time-based trigger and immediately continues. Pulses begin after the delay and repeat at the specified period. Use Wait trigger done for finite counts. A count of -1 repeats until the sequence stops or finishes; do not wait for completion. Arm once before a loop.",
    14: "Starts continuous velocity motion. By default continues after issuing the command. With Wait for target velocity enabled, waits until actual velocity is within tolerance. The axis keeps moving.",
    15: "Commands the selected axis to halt. Normally waits for the halt to complete; uncheck Wait for completion to continue after issuing the command.",
    16: "Checks the data item once. If the comparison is true, finishes the entire sequence; otherwise continues to the next enabled step. Does not itself command a halt.",
    17: "Sets or clears the encoder homed flag without performing a homing movement. Continues after the flag is set successfully.",
    18: "Checks the data item once and jumps to the True or False destination. If no False destination is specified, continues to the next enabled step. A raw branch is a jump, not an automatic If/Else block.",
    20: "Executes the selected independent PVT profile (0–31), or the currently bound asyn ProfileMove profile if no ID is selected. By default waits for completion; disable waiting to continue with other steps. Load or prepare the profile separately. Stop or timeout aborts the group.",
    21: "Arms pulses for the next PVT move in this sequence. Timing is relative to trajectory interpolation, not initial positioning. Uses the configured PVT trigger output.",
    22: "Waits for completion of a nonblocking PVT move owned by this sequence.",
    23: "Waits for the armed PVT pulses and final pulse completion. The trajectory may still be moving.",
    24: "Aborts the PVT move owned by this sequence and waits for standstill.",
    19: "Jumps directly to the selected enabled step. A backward jump creates a loop; no automatic repetition limit is imposed.",
}

FIELD_HELP = {
    "Enable": "Disabled steps are skipped during sequence execution.",
    "Name": "Optional descriptive name used in the editor and jump target selectors.",
    "Axis": "Select the axis affected by this action.",
    "TimeoutMs": "Maximum wait before a step error. Zero disables the timeout, except for Wait time where this is the duration.",
    "arg:wait": "If enabled, wait for the action-specific completion condition.",
    "arg:tol": "Allowed absolute difference between actual and requested velocity, in axis velocity units. Zero requires an exact match.",
    "arg:id": "Trigger identifier (zero is valid). Use the same ID in the corresponding Wait trigger done step.",
    "arg:defaults": "Capture current axis velocity, acceleration and deceleration at sequence start.",
    "arg:reverse": "Use the negative of the captured axis speed for velocity motion.",
    "arg:target": "Destination step; execution jumps directly to it.",
    "arg:true_step": "Destination when the comparison is true.",
    "arg:false_step": "Destination when false; Next enabled step means fallthrough.",
}

def action_help(step):
    action = step["Action"]
    result = ACTION_HELP[action]
    if action in (11,13):
        result += " Remaining triggers are cleared when the sequence finishes."
    if action == 14:
        result += (" Current mode: wait for target velocity." if arg_value(step,"wait","0") != "0"
                   else " Current mode: continue immediately after command.")
    if not step["Enable"]:
        result += " This step is disabled and will be skipped."
    return result
