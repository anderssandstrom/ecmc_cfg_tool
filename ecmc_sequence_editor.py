"""Offline graphical sequence editor; IOC transport deliberately separate."""
import json
from pathlib import Path
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_sequence_model import ACTIONS, FIELDS, new_step, dumps, loads


class SequenceFlow(QtWidgets.QListWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDefaultDropAction(QtCore.Qt.MoveAction)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)

    def dropEvent(self, event):
        if event.source() is self.owner.library:
            index = self.indexAt(event.pos()).row()
            self.owner.add_step(index=index if index >= 0 else self.count())
            event.acceptProposedAction()
        elif event.source() is self:
            super().dropEvent(event)
            self.owner.dirty = True
            self.owner.refresh_status()
        else:
            event.ignore()


class SequenceEditor(QtWidgets.QWidget):
    def __init__(self, prefix="", demo=False):
        super().__init__()
        self.prefix = prefix
        self.dirty = False
        self.protected = True
        self.current = None
        self.demo = demo
        self.sequence_id = None
        self.sequence_pv_prefix = ''
        self._monitors = {}
        self._live_timer = QtCore.QTimer(self)
        self._live_timer.setInterval(150)
        self._live_timer.timeout.connect(self._update_execution)
        self._live_status = 'Offline'
        layout = QtWidgets.QVBoxLayout(self)
        toolbar = QtWidgets.QHBoxLayout()
        for title, callback in (("Load file", self.load_file),
                                ("Save file", self.save_file),
                                ("Duplicate", self.duplicate),
                                ("Delete", self.remove)):
            button = QtWidgets.QPushButton(title)
            button.clicked.connect(callback)
            toolbar.addWidget(button)
        self.follow = QtWidgets.QCheckBox('Follow execution')
        self.follow.setChecked(True)
        toolbar.addWidget(self.follow)
        toolbar.addStretch()
        layout.addLayout(toolbar)
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.library = QtWidgets.QListWidget()
        self.library.addItems(ACTIONS)
        self.library.setDragEnabled(True)
        self.library.itemDoubleClicked.connect(lambda _: self.add_step())
        split.addWidget(self.library)
        self.flow = SequenceFlow(self)
        split.addWidget(self.flow)
        self.props = QtWidgets.QPlainTextEdit()
        self.props.setPlaceholderText("Select a step to edit its properties")
        split.addWidget(self.props)
        split.setSizes([150, 320, 240])
        layout.addWidget(split, 1)
        self.flow.currentItemChanged.connect(self.select_step)
        self.props.textChanged.connect(self.edit_properties)
        self.status = QtWidgets.QLabel()
        layout.addWidget(self.status)
        self.refresh_status()

    def set_write_protected(self, protected):
        self.protected = bool(protected)

    def refresh_status(self):
        self.status.setText(f"{self.prefix} | {self.flow.count()} steps | "
                            + ("Unsaved changes" if self.dirty else "Saved / unchanged")
                            + " | " + self._live_status)

    def showEvent(self, event):
        super().showEvent(event)
        if self.sequence_id is None or self.demo:
            return
        # Do not guess a record prefix for a custom-configured sequence.
        base = self.sequence_pv_prefix.rstrip(":-")
        if not base:
            self._live_status = "No sequence PV prefix"
            self.refresh_status()
            return
        from ecmc_pv_subscriptions import shared_subscriptions
        try:
            for suffix in ("Running", "StepIndex", "State", "ErrorText"):
                self._monitors[suffix] = shared_subscriptions.acquire(base + "-" + suffix)
        except Exception:
            self._release_execution()
            self._live_status = "Monitor unavailable"
            self.refresh_status()
            return
        self._live_timer.start()

    def _release_execution(self):
        self._live_timer.stop()
        for monitor in self._monitors.values():
            monitor.close()
        self._monitors.clear()
        self.highlight_execution(None)

    def hideEvent(self, event):
        self._release_execution()
        super().hideEvent(event)

    def closeEvent(self, event):
        self._release_execution()
        super().closeEvent(event)

    def _update_execution(self):
        values = {}
        for key, monitor in self._monitors.items():
            sample = monitor.snapshot()
            values[key] = sample.get("value") if sample.get("connected") else None
        try:
            running = int(values["Running"]) != 0
            index = int(values["StepIndex"])
        except (KeyError, TypeError, ValueError):
            self.highlight_execution(None)
            self._live_status = "Execution monitor disconnected"
            self.refresh_status()
            return
        self._live_status = f"IOC state: {values.get('State')} | Step: {index}"
        if running:
            self._live_status += " | Running"
        self.highlight_execution(index if running else None)
        self.refresh_status()

    def highlight_execution(self, step_id):
        # Only highlight the observed active step; branches can skip any ID.
        # A local draft is not necessarily the sequence running on the IOC.
        active = None
        for i in range(self.flow.count()):
            item = self.flow.item(i)
            match = step_id is not None and not self.dirty and item.data(QtCore.Qt.UserRole)["id"] == step_id
            item.setBackground(QtGui.QBrush(QtGui.QColor("#b5ebbd")) if match else QtGui.QBrush())
            item.setForeground(QtGui.QBrush(QtGui.QColor("#173b20")) if match else QtGui.QBrush())
            if match:
                active = item
        if active is not None and self.follow.isChecked():
            self.flow.scrollToItem(active)

    def steps(self):
        return [self.flow.item(i).data(QtCore.Qt.UserRole)
                for i in range(self.flow.count())]

    def insert(self, step, index):
        item = QtWidgets.QListWidgetItem()
        item.setData(QtCore.Qt.UserRole, step)
        self.label(item, step)
        self.flow.insertItem(index, item)
        return item

    def label(self, item, step):
        item.setText(f"{step['id']:03d}  {ACTIONS[step['Action']]}  "
                     f"{step.get('Name', '')}" + ("" if step["Enable"] else " [disabled]"))

    def add_step(self, checked=False, index=None):
        action = self.library.currentRow()
        if action < 0:
            return
        step = new_step(action)
        step["id"] = max((s["id"] for s in self.steps()), default=-1) + 1
        item = self.insert(step, self.flow.count() if index is None else index)
        self.flow.setCurrentItem(item)
        self.dirty = True
        self.refresh_status()

    def select_step(self, item, previous=None):
        self.current = item
        self.props.blockSignals(True)
        self.props.setPlainText(json.dumps(item.data(QtCore.Qt.UserRole), indent=2) if item else "")
        self.props.blockSignals(False)

    def edit_properties(self):
        if self.current is None:
            return
        try:
            step = json.loads(self.props.toPlainText())
            if step["id"] != self.current.data(QtCore.Qt.UserRole)["id"]:
                raise ValueError("Step ID cannot be changed here")
            dumps([step])
        except (ValueError, TypeError, KeyError):
            self.props.setStyleSheet("border: 1px solid red")
            return
        self.props.setStyleSheet("")
        self.current.setData(QtCore.Qt.UserRole, step)
        self.label(self.current, step)
        self.dirty = True
        self.refresh_status()

    def duplicate(self):
        if self.current is None:
            return
        step = dict(self.current.data(QtCore.Qt.UserRole))
        step["id"] = max(s["id"] for s in self.steps()) + 1
        self.flow.setCurrentItem(self.insert(step, self.flow.currentRow()+1))
        self.dirty = True
        self.refresh_status()

    def remove(self):
        if self.flow.currentRow() >= 0:
            self.flow.takeItem(self.flow.currentRow())
            self.dirty = True
            self.refresh_status()

    def load_file(self):
        if self.dirty and QtWidgets.QMessageBox.question(self, "Load sequence",
                "Discard unsaved local changes?") != QtWidgets.QMessageBox.Yes:
            return
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load sequence", "", "Sequence (*.yaml *.json);;All files (*)")
        if not filename:
            return
        try:
            steps = loads(Path(filename).read_text(encoding="utf-8"))
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "Load failed", str(ex))
            return
        self.flow.clear()
        for step in steps:
            self.insert(step, self.flow.count())
        self.dirty = False
        self.refresh_status()

    def save_file(self):
        filename, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save sequence", "sequence.yaml", "Sequence (*.yaml *.json)")
        if not filename:
            return
        try:
            Path(filename).write_text(dumps(self.steps()), encoding="utf-8")
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "Save failed", str(ex))
            return
        self.dirty = False
        self.refresh_status()
