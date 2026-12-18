"""On-demand compile metadata; never reads arbitrary live PLC variables."""
import secrets
import threading
import time

_lock = threading.Lock()
_next_request = {}


def parse_metadata(payload, token):
    raw = payload.encode('utf-8') if isinstance(payload, str) else bytes(payload)
    if not 0 < len(raw) <= 65536:
        raise ValueError('Invalid PLC metadata size')
    header, length, body = raw.split(b'\n', 2)
    if header != f'ECMCPLC1 {token}'.encode():
        raise ValueError('PLC response replaced by another request; refresh again')
    size = int(length)
    if size < 0 or size >= len(body) or body[size:size+1] != b'\n':
        raise ValueError('Truncated PLC source')
    source = body[:size].decode('utf-8')
    variables = []
    for line in body[size+1:].splitlines():
        scope, name = line.decode('utf-8').split('\t', 1)
        if scope not in ('L', 'G') or not name:
            raise ValueError('Invalid PLC variable metadata')
        variables.append(('Local' if scope == 'L' else 'Global', name))
    return source, variables


def fetch_metadata(prefix, index, timeout=2.0, epics_module=None):
    """Run on a worker thread. Reads only passive diagnostic records."""
    prefix = prefix.rstrip(':')
    with _lock:
        now = time.monotonic()
        if now < _next_request.get(prefix, 0):
            raise RuntimeError('Wait one second between requests to this IOC')
        _next_request[prefix] = now + 1.0
    if epics_module is None:
        import epics as epics_module
    base = f'{prefix}:PLC{int(index):02d}-'
    token = secrets.randbelow(2147483647) + 1
    def put(suffix, value):
        if epics_module.caput(base+suffix, value, wait=True, timeout=timeout) != 1:
            raise RuntimeError('PLC request failed or rate limited; retry after one second')
    put('DiagCmd', token)
    put('DiagStat.PROC', 1)
    status = epics_module.caget(base+'DiagStat', use_monitor=False, timeout=timeout)
    if status != token:
        raise RuntimeError('PLC metadata unavailable or response replaced; refresh again')
    put('DiagData.PROC', 1)
    payload = epics_module.caget(base+'DiagData', as_string=False, use_monitor=False, timeout=timeout)
    if payload is None:
        raise RuntimeError('PLC waveform unavailable')
    return parse_metadata(payload, token)


def fetch_values(prefix, index, page, timeout=3.0, epics_module=None):
    if not 0 <= page < 64:
        raise ValueError('Invalid PLC variable page')
    prefix = prefix.rstrip(':')
    with _lock:
        now = time.monotonic()
        if now < _next_request.get(prefix, 0):
            raise RuntimeError('Wait one second between requests to this IOC')
        _next_request[prefix] = now + 1.0
    if epics_module is None:
        import epics as epics_module
    base = f'{prefix}:PLC{int(index):02d}-'
    token = -((secrets.randbelow((1<<25)-1)+1)*64+page)
    def put(suffix, value):
        if epics_module.caput(base+suffix, value, wait=True, timeout=timeout) != 1:
            raise RuntimeError('PLC snapshot request failed or rate limited')
    put('DiagCmd', token)
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        put('DiagStat.PROC',1)
        if epics_module.caget(base+'DiagStat',use_monitor=False,timeout=timeout)==token:
            put('DiagData.PROC',1)
            raw = epics_module.caget(base+'DiagData',as_string=False,use_monitor=False,timeout=timeout)
            return parse_values(raw,token,page)
        time.sleep(.05)
    raise RuntimeError('PLC snapshot timed out: PLC may be disabled or IOC may require an update')

def parse_values(payload, token, page):
    raw = payload.encode() if isinstance(payload,str) else bytes(payload)
    header,*lines = raw.splitlines()
    magic, received, start, size = header.decode().split()
    size=int(size)
    if magic!='ECMCPLCV1' or int(received)!=token or int(start)!=page*32 or not 0<size<=32 or len(lines)!=size:
        raise ValueError('Invalid or replaced PLC snapshot')
    return {page*32+i:float(line) for i,line in enumerate(lines)}


def registered_index_at(line, offset, variables):
    """Resolve an exact registered name at a Python character offset."""
    import re
    # Do not interpret names in comments.
    code = re.split(r'//|#', line, maxsplit=1)[0]
    matches = []
    for index, (_, name) in enumerate(variables):
        for match in re.finditer(r'(?<![\w.])'+re.escape(name)+r'(?![\w.])', code):
            if match.start() <= offset < match.end():
                matches.append((len(name), index))
    if not matches:
        return None
    matches.sort(reverse=True)
    if len(matches)>1 and matches[0][0]==matches[1][0]:
        return None
    return matches[0][1]


def watchable_indices(source, variables):
    """Exclude expression-local declarations without renumbering IOC metadata.
    
    Conservative across lexical scopes: a shadowed registered name is not
    offered for online inspection anywhere in this source.
    """
    import re
    code = re.sub(r"""//[^\n]*|\#[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'""", " ", source)
    locals_ = set(re.findall(r"\bvar\s+([A-Za-z_][A-Za-z0-9_]*)", code))
    return {i for i, (_, name) in enumerate(variables) if name not in locals_}


def fast_sampler_source(plc_index, scope, name):
    """Map registered scalar names to the ECMC sampler's native resolver.

    Do not guess paths for expression locals, special PLC variables or
    unsupported metadata. The IOC validates the binding again on Start.
    """
    import re
    if not isinstance(name, str):
        return None
    if scope == "Local" and re.fullmatch(r"static\.[A-Za-z_][\w.]*", name, re.ASCII):
        index = str(plc_index)
        if not re.fullmatch(r"[0-9]+", index):
            return None
        source = f"plcs.plc{int(index)}.{name}"
    elif scope == "Global" and re.fullmatch(r"global\.[A-Za-z_][\w.]*", name, re.ASCII):
        source = "plcs." + name
    elif scope == "Global" and re.fullmatch(r"(?:ax[0-9]+|ec[0-9]+\.s[0-9]+)\.[A-Za-z_][\w.]*", name, re.ASCII):
        # Resolve the registered PLC data interface, not a guessed axis PV.
        source = "plcs." + name
    else:
        return None
    return source if len(source) <= 96 else None


def writable_plc_name(scope, name):
    import re
    prefix = {"Local": "static", "Global": "global"}.get(scope)
    return bool(prefix and isinstance(name, str) and len(name) <= 95
                and re.fullmatch(prefix + r"\.[A-Za-z_][A-Za-z0-9_.]*", name))


def write_plc_once(prefix, index, scope, name, value, timeout=3.0, command_client=None):
    """Submit once; never retry a write after ambiguous transport failure."""
    import math
    from ecmc_command_client import LongCommandClient, command_transaction
    from ecmc_epics import EpicsClient
    if not writable_plc_name(scope, name) or not math.isfinite(value):
        raise ValueError("Invalid PLC scalar or value")
    index = int(index)
    if index < 0:
        raise ValueError("Invalid PLC index")
    client = command_client or LongCommandClient.for_ioc(EpicsClient(timeout=timeout), prefix)
    with command_transaction(client.command_pv):
        token = int(client.query("GetPLCWriteToken()")) + 1
        if not 0 < token <= 2147483647:
            raise RuntimeError("PLC write token exhausted")
        try:
            response = client.query(f"WritePLCVarOnce({index},{name},{value:.17g},{token})", process=False)
            # BOUT processes the dedicated record once; never retry a rejected write.
            if response != "OK":
                raise RuntimeError("Write not confirmed: " + response)
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                state = int(client.query(f"GetPLCWriteStatus({token})"))
                if state == 3:
                    return token
                if state == 4:
                    raise RuntimeError("Request cancelled by IOC")
                if state == 0:
                    raise RuntimeError("Request status unavailable or replaced")
                time.sleep(.05)
            raise RuntimeError("Acknowledgement timed out")
        except Exception as exc:
            raise RuntimeError(f"{exc}; verify the PLC value before any further write (no retry)") from exc


def fetch_write_enabled(prefix, timeout=0.5, epics_module=None):
    """Read IOC admission status; unavailable or invalid means unknown."""
    try:
        if epics_module is None:
            import epics as epics_module
        pv = epics_module.PV(prefix.rstrip(':') + ':MCU-PlcWriteEna-RB',
                             auto_monitor=False, connection_timeout=timeout)
        if not pv.wait_for_connection(timeout=timeout):
            return None
        data = pv.get_with_metadata(use_monitor=False, timeout=timeout)
        if not data or data.get('severity') not in (0, 1, 2):
            return None
        value = data.get('value')
        if value not in (0, 1):
            return None
        if not value:
            return False
        command = epics_module.PV(prefix.rstrip(':') + ':MCU-CmdLong.BOUT',
                                  auto_monitor=False, connection_timeout=timeout)
        if not command.wait_for_connection(timeout=timeout):
            return None
        access = getattr(command, 'write_access', None)
        return bool(access) if access is not None else None
    except Exception:
        return None
