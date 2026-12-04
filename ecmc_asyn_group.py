"""Startup publication group metadata; no periodic polling or runtime writes."""
import re
from qt_compat import QtCore, QtWidgets
from ecmc_epics import EpicsClient
from ecmc_command_client import CommandClient


def read_asyn_group(prefix, object_name, timeout=1.0, client=None):
    if not re.fullmatch(r"(?:ax[0-9]+|ec[0-9]+\.s[0-9]+)", object_name):
        raise ValueError("Invalid ECMC object")
    command = "GetAsynGroup(" + object_name + ")"
    if len(command) > 39:
        raise ValueError("Object command exceeds legacy transport")
    try:
        client = client or CommandClient.for_ioc(EpicsClient(timeout=timeout), prefix)
        result = client.query(command)
        if not re.fullmatch(r"-?[0-9]+", str(result).strip()):
            return None
        value = int(result)
        return value if -1 <= value <= 2147483647 else None
    except Exception:
        return None


def group_caption(value):
    return "Asyn group: " + ("unavailable" if value is None else
                            "automatic" if value == -1 else str(value))


class GroupSignals(QtCore.QObject):
    finished = QtCore.Signal(object) if hasattr(QtCore, "Signal") else QtCore.pyqtSignal(object)


class GroupTask(QtCore.QRunnable):
    def __init__(self, prefix, object_name, generation):
        super().__init__()
        self.prefix, self.object_name, self.generation = prefix, object_name, generation
        self.signals = GroupSignals()

    def run(self):
        try:
            result = read_asyn_group(self.prefix, self.object_name)
        except Exception:
            result = None
        self.signals.finished.emit((self.generation, result))


class AsynGroupLabel(QtWidgets.QLabel):
    def __init__(self, parent=None):
        super().__init__("Asyn group: —", parent)
        self._generation = 0
        self.setToolTip("Configured startup publication group; automatic means independently balanced. Unavailable on older IOCs or on communication failure.")

    def request(self, prefix, object_name):
        self._generation += 1
        self.setText("Asyn group: …")
        task = GroupTask(prefix, object_name, self._generation)
        task.signals.finished.connect(self._finished)
        QtCore.QThreadPool.globalInstance().start(task)

    def _finished(self, result):
        generation, value = result
        if generation == self._generation:
            self.setText(group_caption(value))
