"""Persistent Python stacks for fatal native GUI faults; no EPICS operations."""
import faulthandler
import os
from pathlib import Path
import sys
import traceback

_stream = None

def enable_fault_log(directory=None):
    global _stream
    if _stream is not None: return _stream.name
    try:
        if directory is None:
            from qt_compat import QtCore
            directory=Path(QtCore.QStandardPaths.writableLocation(QtCore.QStandardPaths.GenericCacheLocation))/"ecmc_cfg_tool"/"crashes"
        directory=Path(directory)
        directory.mkdir(parents=True,exist_ok=True)
        stream=(directory/f"fault-{os.getpid()}.log").open("a",buffering=1)
        stream.write(f"Python {sys.version}\nExecutable: {sys.executable}\n")
        faulthandler.enable(file=stream,all_threads=True)
        _stream=stream  # Keep the descriptor alive for the signal handler.
        previous=sys.excepthook
        def report(exc_type,value,tb):
            traceback.print_exception(exc_type,value,tb,file=stream)
            stream.flush()
            previous(exc_type,value,tb)
        sys.excepthook=report
        print("ECMC crash diagnostics: "+stream.name,file=sys.stderr)
        return stream.name
    except (OSError,RuntimeError):
        return None
