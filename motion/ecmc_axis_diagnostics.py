"""Axis diagnostic interface mappings from ecmcAxis.ui and ecmcAxisExpert.ui.

Native coordinates and motor record user coordinates are deliberately separate.
"""
NATIVE = (
    ("Motion", (("Actual position","-PosAct"), ("Target position","-TgtPosCmd"), ("Following error","-PosErr"), ("Actual velocity","-VelAct"), ("Target velocity","-TgtVelCmd"), ("Position units","-TgtPosCmd.EGU"), ("Tweak distance","-TwkDstCmd"))),
    ("State", (("Enable command","-EnaCmd"), ("Enable command RB","-EnaCmd-RB"), ("Auto execute","-AutoExecuteOnTargetPos-RB"), ("Enabled","-EnaAct"), ("Busy","-Busy"), ("Moving","-Moving"), ("Homed","-Homed"), ("At target","-AtTarget"), ("Sequence state","-SeqState"), ("Motion command","-MtnCmd"), ("Blocked","-Blocked"), ("In realtime","-InRT"))),
    ("Homing", (("Procedure","-movHomCmd"),)),
    ("Interlocks", (("Forward limit","-LimFwd"), ("Backward limit","-LimBwd"), ("Home switch","-HomeSwitch"), ("Forward interlock","-SumIlockFwd"), ("Backward interlock","-SumIlockBwd"), ("Interlock text","-IlockTxt"))),
    ("ECMC soft limits", (("Lower limit (dial)","-CfgDLLM"), ("Upper limit (dial)","-CfgDHLM"), ("Forward enabled","-SftLimFwdEna-RB"), ("Backward enabled","-SftLimBwdEna-RB"), ("Forward interlock","-SftLimFwdIlock"), ("Backward interlock","-SftLimBwdIlock"), ("Forward enable command","-SftLimFwdEna"), ("Backward enable command","-SftLimBwdEna"))),
    ("Encoder source", (("Encoder source","-EncSrcTyp-RB"),)),
    ("Trajectory", (("Trajectory type","-TrajType"), ("Trajectory source","-TrjSrcTyp-RB"), ("Actual setpoint","-PosSet"), ("Acceleration command","-AccCmd"), ("Deceleration command","-DecCmd"))),
    ("Controller", (("Kp","-Ctrl-Kp"), ("Ki","-Ctrl-Ki"), ("Kd","-Ctrl-Kd"))),
    ("Diagnostics", (("Error ID","-ErrId"), ("Warning ID","-WrnId"), ("Message","-MsgTxt"), ("Encoder count","-EncCnt"), ("Selected encoder RB","-SetEncIdCmd-RB"), ("Encoder selection mode","-EncMode-RB"), ("Drive type","-DrvType"), ("Drive mode","-DrvMode"), ("Safety group","-SS1-GrpNam"), ("Safety active","-SS1-EnaAct"), ("Safety velocity maximum","-SS1-VelMaxLim"), ("Safety velocity restriction","-SS1-VelRestLim"))),
)
MOTOR = (
    ("Motion (motor record user coordinates)", (("Actual position",".RBV"), ("Requested position",".VAL"), ("Velocity setting",".VELO"), ("Acceleration time",".ACCL"), ("Units",".EGU"), ("Tweak distance",".TWV"))),
    ("State", (("Done moving",".DMOV"), ("Enable command",".CNEN"), ("Motor status word",".MSTA"), ("Limit violation",".LVIO"))),
    ("Limits", (("High limit switch",".HLS"), ("Low limit switch",".LLS"), ("High software limit",".HLM"), ("Low software limit",".LLM"))),
)
def axis_signals(base, interface):
    if interface not in ("native","motor"):
        raise ValueError("Unknown axis interface")
    if not base:
        return ()
    return tuple((group, tuple((label,base+suffix) for label,suffix in rows))
                 for group,rows in (NATIVE if interface == "native" else MOTOR))

NATIVE_EDIT = {"-CfgDLLM","-CfgDHLM","-TgtPosCmd","-TgtVelCmd","-AccCmd","-DecCmd","-TwkDstCmd","-Ctrl-Kp","-Ctrl-Ki","-Ctrl-Kd"}
MOTOR_EDIT = {".VAL",".VELO",".ACCL",".TWV",".HLM",".LLM"}
NATIVE_ACTIONS = (("Enable","-EnaCmd",(1,)),("Disable","-EnaCmd",(0,)),
                  ("Execute","-ExeCmd",(0,1)),("Tweak −","-TwkBwdCmd",(0,1)),
                  ("Tweak +","-TwkFwdCmd",(0,1)),("Reset error","-ErrRst",(1,0)))
MOTOR_ACTIONS = (("Enable",".CNEN",(1,)),("Disable",".CNEN",(0,)),
                 ("Home forward",".HOMF",(1,)),("Home reverse",".HOMR",(1,)),
                 ("Tweak −",".TWR",(1,)),("Tweak +",".TWF",(1,)))

BOOL_COMMANDS = {"-EnaCmd",".CNEN","-SftLimFwdEna","-SftLimBwdEna"}
BOOL_STATUS = {"-SS1-EnaAct","-SftLimFwdEna-RB","-SftLimBwdEna-RB","-SftLimFwdIlock","-SftLimBwdIlock","-EnaCmd-RB","-AutoExecuteOnTargetPos-RB","-EnaAct","-Busy","-Moving",
               "-Homed","-AtTarget","-Blocked","-InRT","-LimFwd","-LimBwd",
               "-HomeSwitch","-SumIlockFwd","-SumIlockBwd",".DMOV",".LVIO",".HLS",".LLS"}
MOTION_ENUMS = {"-MtnCmd","-movHomCmd"}

def format_axis_value(value, precision=8):
    if value is None:
        return "—"
    if isinstance(value,float):
        return f"{value:.{precision}g}"
    return str(value)

def format_axis_precision(value, decimals=None, fallback=8):
    """Format floating readbacks with EPICS decimal-place precision."""
    import math
    if isinstance(value, float) and math.isfinite(value):
        try:
            places = int(decimals)
            if float(decimals) == places and 0 <= places <= 15:
                return f"{value:.{places}f}"
        except (ValueError, TypeError, OverflowError):
            pass
    return format_axis_value(value, fallback)

# Native hard-limit inputs are active-low, unlike motor record HLS/LLS.
ACTIVE_LOW_STATUS = {"-LimFwd","-LimBwd"}

def axis_status_value(suffix, value):
    if suffix in ACTIVE_LOW_STATUS and value in (0,1):
        return 1-int(value)
    return value

def native_soft_bounds(low, high, low_enabled, high_enabled):
    """Only enabled limits constrain a target; unknown state fails closed."""
    import math
    if low_enabled not in (0,1) or high_enabled not in (0,1):
        raise ValueError("Native soft-limit enable status unavailable")
    if low_enabled and (low is None or not math.isfinite(low)):
        raise ValueError("Native lower soft limit unavailable")
    if high_enabled and (high is None or not math.isfinite(high)):
        raise ValueError("Native upper soft limit unavailable")
    lower = low if low_enabled else -math.inf
    upper = high if high_enabled else math.inf
    if lower > upper:
        raise ValueError("Native soft limits reversed")
    return lower, upper

# EPICS motorApp/MotorSrc/motor.h, little-endian msta_field.Bits.
MSTA_BITS = ("Direction", "Done", "Plus limit", "Home switch",
             "Slip enabled", "Position maintenance", "Slip/stall",
             "Encoder home", "Encoder present", "Problem", "Moving",
             "Gain support", "Communication error", "Minus limit", "Homed")

def decode_msta(value):
    try:
        word = int(value)
        if not 0 <= word <= 0xffffffff or float(value) != word:
            return {}
    except (TypeError, ValueError, OverflowError):
        return {}
    return {label: (word >> bit) & 1 for bit,label in enumerate(MSTA_BITS)}


def position_trend_pvs(base, interface):
    """Compare like coordinates; include instantaneous trajectory setpoint for native axes."""
    suffixes = ("-PosAct", "-TgtPosCmd", "-PosSet") if interface == "native" else (".RBV", ".VAL")
    return [base + suffix for suffix in suffixes]


def axis_alarm_summary(samples, native=True):
    """Summarize only known readbacks; never treat missing status as healthy."""
    faults, warnings, unknown = [], [], []
    def flag(key, label, target, expected=1):
        value = axis_status_value(key, samples.get(key))
        if value not in (0, 1):
            unknown.append(label)
        elif value == expected:
            target.append(label)
    if native:
        for key, label, target in (('-ErrId','Error',faults),('-WrnId','Warning',warnings)):
            try:
                raw = samples.get(key)
                code = int(raw)
                if code != float(raw):
                    raise ValueError()
                if code:
                    text = samples.get('-MsgTxt') if key == '-ErrId' else ''
                    target.append(f'{label} 0x{code:X}' + (f': {text}' if isinstance(text,str) and text.strip() else ''))
            except (TypeError, ValueError, OverflowError):
                unknown.append(label)
        for key,label in (('-Blocked','Motion blocked'),('-SumIlockFwd','Forward interlock'),('-SumIlockBwd','Backward interlock')):
            flag(key,label,faults)
        for key,label in (('-LimFwd','Forward hard limit'),('-LimBwd','Backward hard limit'),('-SftLimFwdIlock','Forward soft limit'),('-SftLimBwdIlock','Backward soft limit')):
            flag(key,label,warnings)
        flag('-InRT','Not in realtime',faults,0)
        if samples.get('-IlockTxt') and any(samples.get(k)==1 for k in ('-Blocked','-SumIlockFwd','-SumIlockBwd')):
            faults.append(str(samples['-IlockTxt']))
    else:
        bits=decode_msta(samples.get('.MSTA'))
        if not bits:
            unknown.append('Motor status')
        else:
            for name in ('Problem','Communication error','Slip/stall'):
                if bits[name]:
                    faults.append(name)
        for key,label in (('.LVIO','Software limit violation'),('.HLS','High limit switch'),('.LLS','Low limit switch')):
            flag(key,label,warnings)
    severity = 'fault' if faults else 'warning' if warnings else 'unknown' if unknown else 'ok'
    messages = faults + warnings
    if native:
        # Prefer specific observed evidence over aggregate interlock flags.
        causes = []
        if samples.get('-InRT') == 0:
            causes.append('Axis outside realtime; inspect IOC/thread state')
        for direction, hard, soft, aggregate in (
            ('Forward','-LimFwd','-SftLimFwdIlock','-SumIlockFwd'),
            ('Backward','-LimBwd','-SftLimBwdIlock','-SumIlockBwd')):
            if samples.get(aggregate) != 1:
                continue
            if axis_status_value(hard,samples.get(hard)) == 1:
                causes.append(direction + ' hard limit active')
            if samples.get(soft) == 1:
                causes.append(direction + ' soft limit active')
            if axis_status_value(hard,samples.get(hard)) != 1 and samples.get(soft) != 1:
                causes.append(direction + ' interlock source not resolved; inspect interlock text and linked hardware')
        if samples.get('-Blocked') == 1 and not causes:
            causes.append('Motion blocked; inspect axis message and interlock text')
        if causes:
            messages.insert(0,'Diagnostic clues: ' + '; '.join(causes))
    if unknown:
        messages.append('Unavailable: ' + ', '.join(unknown))
    return severity, ' · '.join(messages) if messages else 'No active reported alarms or interlocks'

def display_decimal_places(value, fallback=3):
    """Validate a PREC field without accepting fractional or invalid values."""
    try:
        places = int(value)
        if float(value) == places and 0 <= places <= 15:
            return places
    except (TypeError, ValueError, OverflowError):
        pass
    return fallback


def format_engineering_value(value, decimals=3):
    """Known engineering quantities are decimal, even when CA returns an integer."""
    if value is None:
        return "—"
    try:
        import math
        number = float(value)
        if math.isfinite(number):
            return f"{number:.{display_decimal_places(decimals)}f}"
    except (TypeError, ValueError, OverflowError):
        pass
    return format_axis_value(value)
