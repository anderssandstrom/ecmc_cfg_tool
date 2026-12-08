"""Qt-independent EPICS client and PV naming helpers.

Preserves the legacy epicsPV, pyepics and CLI backend selection.
"""
import re
import math
import shutil
import subprocess
from numbers import Integral

FLOAT_DISPLAY_COMMA_RE = re.compile(r'^[+-]?(?:(?:\d+,\d*)|(?:,\d+)|(?:\d+(?:,\d*)?[eE][+-]?\d+)|(?:,\d+[eE][+-]?\d+))$')

class EpicsClient:
    def __init__(self, timeout=2.0):
        self.timeout = float(timeout)
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError('EPICS timeout must be finite and positive')
        self.backend = None
        self._epics = None
        self._epicspv_mod = None
        self._epicspv_cache = {}
        self._caput_bin = shutil.which('caput')
        self._caget_bin = shutil.which('caget')
        self._cli_available = bool(self._caput_bin and self._caget_bin)

        try:
            import epicsPV  # type: ignore

            self._epicspv_mod = epicsPV
        except Exception:
            self._epicspv_mod = None

        try:
            import epics  # type: ignore

            self._epics = epics
        except Exception:
            self._epics = None

        if self._epicspv_mod is not None:
            self.backend = 'epicsPV'
            return
        if self._epics is not None:
            self.backend = 'pyepics'
            return

        if self._cli_available:
            self.backend = 'cli'
            return

        raise RuntimeError('No EPICS client available. Install pyepics or ensure caget/caput are in PATH.')

    def _is_missing_ca_dll_error(self, ex):
        msg = str(ex).lower()
        return ('cannot find epics ca dll' in msg) or ('cannot load ca dll' in msg)

    def _fallback_if_backend_unavailable(self, ex):
        """Change backend only when the Channel Access library cannot load."""
        if self.backend not in {'pyepics', 'epicsPV'} or not self._is_missing_ca_dll_error(ex):
            return False

        if self.backend == 'epicsPV':
            self._epicspv_mod = None
            self._epicspv_cache = {}
            if self._epics is not None:
                self.backend = 'pyepics'
                return True

        if self._cli_available:
            self.backend = 'cli'
            self._epics = None
            self._epicspv_mod = None
            self._epicspv_cache = {}
            return True
        return False

    def _epicspv(self, pv):
        cached = self._epicspv_cache.get(pv)
        if cached is not None:
            try:
                cached.setTimeout(float(self.timeout))
            except Exception:
                pass
            return cached
        obj = self._epicspv_mod.epicsPV(str(pv))
        obj.setTimeout(float(self.timeout))
        self._epicspv_cache[pv] = obj
        return obj

    def _parse_cli_caget_value(self, pv, raw_out):
        s = str(raw_out or '').strip()
        if not s:
            return s
        # caget output can include PV name and alarm trailer:
        #   "<pv> <value> SEVR:... STAT:..."
        # Keep only the value payload.
        if s.startswith(str(pv)):
            s = s[len(str(pv)):].strip()
        if ' SEVR:' in s:
            s = s.split(' SEVR:', 1)[0].rstrip()
        if ' STAT:' in s:
            s = s.split(' STAT:', 1)[0].rstrip()
        # Some sites prepend a leading timestamp column, or "<undefined>"
        # when no timestamp is available. Drop those first-column tokens.
        parts = s.split()
        while len(parts) > 1:
            first = parts[0].strip()
            low = first.lower()
            if low in {'<undefined>', 'undefined'}:
                parts.pop(0)
                continue
            # Timestamp-like token (must include separators; plain numeric value
            # like "1" should not be treated as a timestamp).
            if (
                ':' in first
                or 't' in low
                or first.endswith('z')
                or '/' in first
                or '-' in first
                or '.' in first
            ) and any(ch.isdigit() for ch in first):
                parts.pop(0)
                continue
            break
        s = ' '.join(parts)
        # Many caget variants quote string/scalar values.
        if len(s) >= 2 and s[0] == s[-1] and s[0] in {'"', "'"}:
            s = s[1:-1]
        # Locale-dependent caget output may use decimal comma.
        if FLOAT_DISPLAY_COMMA_RE.match(s) and '.' not in s:
            s = s.replace(',', '.')
        return s

    @staticmethod
    def _validate_pv(pv):
        name = str(pv or "").strip()
        if not name or name.startswith("-") or any(ch.isspace() or ord(ch) < 32 for ch in name):
            raise ValueError("Invalid EPICS PV name")
        return name

    def put(self, pv, value, wait=True):
        pv = self._validate_pv(pv)
        if self.backend == 'epicsPV':
            try:
                obj = self._epicspv(str(pv))
                if wait:
                    obj.putWait(value)
                else:
                    obj.putw(value)
                return
            except Exception as ex:
                if self._fallback_if_backend_unavailable(ex):
                    return self.put(pv, value, wait=wait)
                raise

        if self.backend == 'pyepics':
            try:
                ok = self._epics.caput(pv, value, wait=wait, timeout=self.timeout)
                if ok is None or ok <= 0:
                    raise RuntimeError(f'caput failed for {pv}')
                return
            except Exception as ex:
                if self._fallback_if_backend_unavailable(ex):
                    return self.put(pv, value, wait=wait)
                raise

        cmd = [str(self._caput_bin or 'caput'), '-t']
        # In CLI mode, allow non-blocking puts for bulk operations.
        if wait:
            cmd.extend(['-w', str(float(self.timeout))])
        else:
            cmd.extend(['-w', '0'])
        cmd.extend([pv, str(value)])
        proc = subprocess.run(
            cmd,
            universal_newlines=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=self.timeout + 2.0,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f'caput failed for {pv}')

    def get_char_waveform(self, pv, *, with_timestamp=False):
        """Read a NUL-terminated EPICS CHAR waveform without losing line breaks."""
        pv = self._validate_pv(pv)
        timestamp = None
        try:
            if self.backend == 'epicsPV':
                channel = self._epicspv(pv)
                if with_timestamp:
                    sample = channel.getw(req_type=18)  # DBR_TIME_CHAR
                    values = sample['pv_value']
                    timestamp = sample['pv_seconds'], sample['pv_nseconds']
                else:
                    values = channel.getw()
            elif self.backend == 'pyepics':
                if with_timestamp:
                    channel = self._epics.get_pv(pv, timeout=self.timeout)
                    sample = channel.get_with_metadata(form='time', timeout=self.timeout, use_monitor=False)
                    values = sample['value']
                    timestamp = sample['timestamp']
                else:
                    values = self._epics.caget(pv, as_string=False, timeout=self.timeout)
            else:
                caget = str(self._caget_bin)
                wait = ['-w', str(self.timeout)]
                for flags in (['-noname', '-nostat', '-nounit', '-num', '-nord'], ['-t', '-n']):
                    proc = subprocess.run(
                        [caget, *wait, *flags, pv], capture_output=True, text=True,
                        timeout=self.timeout + 2.0,
                    )
                    if proc.returncode == 0:
                        break
                if proc.returncode != 0:
                    raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f'caget failed for {pv}')
                count, *values = proc.stdout.split()
                if int(count) != len(values):
                    raise RuntimeError(f'Invalid CHAR waveform length for {pv}')
        except Exception as ex:
            if self._fallback_if_backend_unavailable(ex):
                return self.get_char_waveform(pv, with_timestamp=with_timestamp)
            raise
        if values is None:
            raise RuntimeError(f'caget failed for {pv}')
        if isinstance(values, Integral):
            values = (values,)
        output = bytes(int(value) & 255 for value in values).split(b'\0', 1)[0].decode('utf-8', errors='replace')
        return (output, timestamp) if with_timestamp else output

    def put_char_waveform(self, pv, value):
        pv=self._validate_pv(pv)
        data=list(value.encode("ascii"))+[0]
        if self.backend=="epicsPV":
            self._epicspv(pv).putWait(data)
        elif self.backend=="pyepics":
            ok=self._epics.caput(pv,data,wait=True,timeout=self.timeout)
            if ok is None or ok<=0: raise RuntimeError("Waveform put failed: "+pv)
        else:
            subprocess.run([self._caput_bin,"-w",str(self.timeout),"-a",pv,str(len(data)),*map(str,data)],
                           check=True,capture_output=True,timeout=self.timeout+2)

    def get_numeric_waveform(self, pv, *, count=None):
        pv=self._validate_pv(pv)
        if self.backend=="epicsPV":
            values=self._epicspv(pv).getw(count=count,use_numpy=False)
        elif self.backend=="pyepics":
            channel=self._epics.get_pv(pv,timeout=self.timeout)
            values=channel.get(count=count,as_numpy=False,use_monitor=False,timeout=self.timeout)
        else:
            proc=subprocess.run([self._caget_bin,"-t","-w",str(self.timeout),pv],
                                check=True,capture_output=True,text=True,timeout=self.timeout+2)
            reported_count,*values=proc.stdout.split()
            if int(reported_count)!=len(values): raise RuntimeError("Invalid waveform length: "+pv)
        if values is None: raise RuntimeError("Waveform read failed: "+pv)
        if isinstance(values,(int,float)): values=[values]
        return [float(v) for v in values]


    def optional_write_access(self, pv):
        """Read CA access rights without writing; None means unknown."""
        if self._epics is None:
            return None
        try:
            timeout = min(self.timeout, 0.25)
            channel = self._epics.get_pv(self._validate_pv(pv), connect=False, timeout=timeout)
            if not channel.wait_for_connection(timeout=timeout):
                return None
            access = channel.write_access
            return bool(access) if access is not None else None
        except Exception:
            return None

    def get_optional(self, pv, as_string=True):
        """Bounded, quiet discovery probe; absence is expected."""
        pv = self._validate_pv(pv)
        timeout = min(self.timeout, 0.25)
        if self._epics is not None:
            try:
                channel = self._epics.get_pv(pv, connect=False, timeout=timeout)
                if not channel.wait_for_connection(timeout=timeout):
                    return None
                return channel.get(as_string=as_string, timeout=timeout, use_monitor=False)
            except Exception:
                return None
        if self._caget_bin:
            try:
                proc = subprocess.run([self._caget_bin, '-t', '-w', str(timeout), pv],
                                      capture_output=True, text=True, timeout=timeout + 1)
                return self._parse_cli_caget_value(pv, proc.stdout) if proc.returncode == 0 else None
            except (OSError, subprocess.TimeoutExpired):
                return None
        return None

    def get(self, pv, as_string=True, *, use_monitor=True):
        pv = self._validate_pv(pv)
        if self.backend == 'epicsPV':
            try:
                obj = self._epicspv(str(pv))
                val = obj.getw()
                if val is None:
                    raise RuntimeError(f'caget failed for {pv}')
                return str(val)
            except Exception as ex:
                if self._fallback_if_backend_unavailable(ex):
                    return self.get(pv, as_string=as_string, use_monitor=use_monitor)
                raise

        if self.backend == 'pyepics':
            try:
                val = self._epics.caget(pv, as_string=as_string, timeout=self.timeout,
                                        use_monitor=use_monitor)
                if val is None:
                    raise RuntimeError(f'caget failed for {pv}')
                return str(val)
            except Exception as ex:
                if self._fallback_if_backend_unavailable(ex):
                    return self.get(pv, as_string=as_string, use_monitor=use_monitor)
                raise

        # Prefer a clean value-only output to avoid PV/alarm text mixing
        # into application-level parsing (e.g. axis object-id discovery).
        cmd = [str(self._caget_bin or 'caget'), '-t', '-w', str(float(self.timeout)), '-noname', '-nostat', '-nounit', pv]
        proc = subprocess.run(
            cmd,
            universal_newlines=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=self.timeout + 2.0,
        )
        if proc.returncode != 0:
            # Some caget variants may not support all formatting flags.
            # Fallback to plain terse mode and parse best-effort.
            proc = subprocess.run(
                [str(self._caget_bin or 'caget'), '-t', '-w', str(float(self.timeout)), pv],
                universal_newlines=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout + 2.0,
            )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or proc.stdout.strip() or f'caget failed for {pv}')
        return self._parse_cli_caget_value(pv, proc.stdout)


def _join_prefix_pv(prefix, suffix):
    p = str(prefix or '').strip()
    s = str(suffix or '').strip()
    if not p:
        return s
    if p.endswith(':'):
        return f'{p}{s}'
    return f'{p}:{s}'


def _proc_pv_for_readback(pv):
    p = str(pv or '').strip()
    if not p:
        return ''
    if '.' in p:
        return f"{p.split('.', 1)[0]}.PROC"
    return f'{p}.PROC'


