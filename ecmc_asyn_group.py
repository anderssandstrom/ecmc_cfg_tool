"""Startup publication group metadata; no periodic polling or runtime writes."""
import re
from qt_compat import QtCore, QtWidgets
from ecmc_epics import EpicsClient


def read_asyn_group(base, timeout=1.0, client=None):
    """Read a static metadata PV, never send an ASCII command."""
    try:
        client = client or EpicsClient(timeout=timeout)
        result = client.get_optional(base + "AsynGroup", as_string=True)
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
    def __init__(self, base, generation):
        super().__init__()
        self.base, self.generation = base, generation
        self.signals = GroupSignals()

    def run(self):
        try:
            result = read_asyn_group(self.base)
        except Exception:
            result = None
        self.signals.finished.emit((self.generation, result))


class AsynGroupLabel(QtWidgets.QLabel):
    def __init__(self, parent=None):
        super().__init__("Asyn group: —", parent)
        self._generation = 0
        self.setToolTip("Configured startup publication group; automatic means independently balanced. Unavailable on older IOCs or on communication failure.")

    def request(self, base):
        self._generation += 1
        self.setText("Asyn group: …")
        task = GroupTask(base, self._generation)
        task.signals.finished.connect(self._finished)
        QtCore.QThreadPool.globalInstance().start(task)

    def _finished(self, result):
        generation, value = result
        if generation == self._generation:
            self.setText(group_caption(value))
