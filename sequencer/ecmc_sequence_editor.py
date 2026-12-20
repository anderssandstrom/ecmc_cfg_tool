"""Offline graphical sequence editor; IOC transport deliberately separate."""
import json
from pathlib import Path
from qt_compat import QtCore, QtGui, QtWidgets
from .ecmc_sequence_model import ACTIONS, FIELDS, new_step, dumps, loads, rename_step_id, remap_order, validate_execution_order, incoming_references, insert_if_else
from .ecmc_sequence_io import SequenceIO, waveform_text
from .ecmc_sequence_export import startup_commands
from .ecmc_sequence_graph_view import SequenceGraph
from .ecmc_sequence_help import ACTION_HELP, FIELD_HELP, action_help
from .ecmc_sequence_workflow_view import WorkflowView
from .ecmc_sequence_workflow import workflow_blocks
from .ecmc_sequence_fields import SCHEMA, COMMON, field_value, edit_field, change_action, step_summary, target_caption, named_target, arg_value


# Palette-only token: never a sequence Action, never saved or sent to an IOC.
IF_ELSE = "if_else"


class TaskSignals(QtCore.QObject):
    finished = (QtCore.Signal if hasattr(QtCore, "Signal") else QtCore.pyqtSignal)(object, str)


class SequenceTask(QtCore.QRunnable):
    def __init__(self, prefix, operation):
        super().__init__()
        self.prefix, self.operation = prefix, operation
        self.signals = TaskSignals()

    def run(self):
        io = None
        try:
            io = SequenceIO(self.prefix)
            result = self.operation(io)
            self.signals.finished.emit(result, "")
        except Exception as ex:
            self.signals.finished.emit(None, str(ex))
        finally:
            if io is not None:
                io.close()


# Keep potentially stalled network filesystem writes out of the IOC command
# pool (in particular, do not queue Stop behind a file save).
_file_save_pool = None


def file_save_pool():
    global _file_save_pool
    if _file_save_pool is None:
        _file_save_pool = QtCore.QThreadPool()
        _file_save_pool.setMaxThreadCount(2)
    return _file_save_pool


class FileSaveTask(QtCore.QRunnable):
    """Write an immutable draft snapshot without waiting on NFS in Qt."""
    def __init__(self, filename, payload):
        super().__init__()
        self.filename, self.payload = filename, payload
        self.signals = TaskSignals()

    def run(self):
        try:
            Path(self.filename).write_text(self.payload, encoding="utf-8")
        except Exception as ex:
            self.signals.finished.emit(self.filename, str(ex))
        else:
            self.signals.finished.emit(self.filename, "")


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
            if index < 0:
                index = self.count()
            elif self.dropIndicatorPosition() == QtWidgets.QAbstractItemView.BelowItem:
                index += 1
            if self.owner.add_step(index=index):
                event.setDropAction(QtCore.Qt.CopyAction)
                event.accept()
            else:
                event.ignore()
        elif event.source() is self:
            source = self.currentRow()
            target = self.indexAt(event.pos()).row()
            if target < 0:
                target = self.count()
            elif self.dropIndicatorPosition() == QtWidgets.QAbstractItemView.BelowItem:
                target += 1
            if source >= 0 and self.owner.reorder_step(source, target):
                # Do not let Qt perform a second implicit move.
                event.setDropAction(QtCore.Qt.MoveAction)
                event.accept()
            else:
                event.ignore()
        else:
            event.ignore()


class SequenceEditor(QtWidgets.QWidget):
    def __init__(self, prefix="", demo=False, axes=(), sequences=(), data_items=()):
        super().__init__()
        self.prefix = prefix
        self.axes = {str(a["id"]): a.get("name", str(a["id"])) for a in axes}
        self.sequences = {str(s["id"]): s.get("name", str(s["id"])) for s in sequences}
        self.data_items = dict(data_items)
        self._field_widgets = {}
        self._invalid_fields = set()
        self.dirty = False
        self.protected = True
        self.current = None
        self.demo = demo
        self.sequence_id = None
        self.sequence_pv_prefix = ''
        self._monitors = {}
        self._baseline = None
        self._task = None
        self._file_task = None
        self._file_snapshot = None
        self._file_status = ""
        self._last_control_state = None
        self._highlight_key = None
        self._attempted_read = False
        self._running = False
        self._last_state = None
        self._revision_live = None
        self._valid = False
        self._armed = False
        self._compile_busy = False
        self._live_timer = QtCore.QTimer(self)
        self._live_timer.setInterval(150)
        self._live_timer.timeout.connect(self._update_execution)
        self._live_status = 'Offline'
        layout = QtWidgets.QVBoxLayout(self)
        toolbar = QtWidgets.QHBoxLayout()
        self.edit_buttons = {}
        for title, callback in (("Load file", self.load_file),
                                ("Save file", self.save_file),
                                ("Export IOC commands", self.export_startup),
                                ("PVT profiles", self.open_pvt_editor),
                                ("Duplicate", self.duplicate),
                                ("Delete", self.remove)):
            button = QtWidgets.QPushButton(title)
            button.clicked.connect(callback)
            toolbar.addWidget(button)
            if title == "Save file":
                self.save_button = button
            if title in ("Load file", "Duplicate", "Delete"):
                self.edit_buttons[title] = button
        self.edit_mode = QtWidgets.QCheckBox("Edit mode")
        self.edit_mode.setChecked(True)
        self.edit_mode.setToolTip("Edit the local draft without live step highlighting or following. "
                                  "IOC changes cannot be applied while a sequence is running.")
        self.edit_mode.toggled.connect(self._edit_mode_changed)
        toolbar.addWidget(self.edit_mode)
        self.follow = QtWidgets.QCheckBox('Follow execution')
        self.follow.setChecked(True)
        self.follow.setToolTip("Scroll to the executing step when not in Edit mode.")
        toolbar.addWidget(self.follow)
        self.view_mode = QtWidgets.QComboBox()
        self.view_mode.addItems(["Workflow", "Flow", "Instructions"])
        toolbar.addWidget(self.view_mode)
        toolbar.addStretch()
        layout.addLayout(toolbar)
        online = QtWidgets.QHBoxLayout()
        self.online_buttons = {}
        for title in ('Read IOC', 'Apply', 'Compile', 'Arm', 'Start', 'Stop', 'Reset'):
            button = QtWidgets.QPushButton(title)
            button.clicked.connect(lambda checked=False, title=title: self.online_action(title))
            online.addWidget(button)
            self.online_buttons[title] = button
        layout.addLayout(online)
        split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self.library = QtWidgets.QListWidget()
        for action, name in enumerate(ACTIONS):
            if action == 18:  # Place the structured editor template above Branch item.
                template = QtWidgets.QListWidgetItem("If / Else")
                template.setData(QtCore.Qt.UserRole, IF_ELSE)
                template.setToolTip("Insert a structured conditional with Then and Else paths. "
                                    "Uses five ordinary ECMC step slots.")
                self.library.addItem(template)
            item = QtWidgets.QListWidgetItem(name)
            item.setData(QtCore.Qt.UserRole, action)
            item.setToolTip(ACTION_HELP.get(action, ""))
            self.library.addItem(item)
        self.library.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.library.setDragDropMode(QtWidgets.QAbstractItemView.DragOnly)
        self.library.setDefaultDropAction(QtCore.Qt.CopyAction)
        self.library.setDragEnabled(True)
        self.library.itemDoubleClicked.connect(
            lambda item: self._insert_library_action(item.data(QtCore.Qt.UserRole),
                                                     self._workflow_insertion()))
        split.addWidget(self.library)
        self.flow = SequenceFlow(self)
        self.views = QtWidgets.QStackedWidget()
        self.workflow = WorkflowView(self)
        self.views.addWidget(self.workflow)
        self.graph = SequenceGraph(self._select_graph_step, self)
        self.views.addWidget(self.graph)
        self.views.addWidget(self.flow)
        self.view_mode.currentIndexChanged.connect(self._change_view)
        split.addWidget(self.views)
        self.properties = QtWidgets.QWidget()
        properties_layout = QtWidgets.QVBoxLayout(self.properties)
        properties_layout.setContentsMargins(4, 4, 4, 4)
        self.step_title = QtWidgets.QLabel("Select a step")
        properties_layout.addWidget(self.step_title)
        self.action_combo = QtWidgets.QComboBox()
        self.action_combo.addItems(ACTIONS)
        for i, description in ACTION_HELP.items():
            self.action_combo.setItemData(i, description, QtCore.Qt.ToolTipRole)
        self.action_combo.currentIndexChanged.connect(self._change_action)
        properties_layout.addWidget(self.action_combo)
        self.action_help = QtWidgets.QLabel()
        self.action_help.setWordWrap(True)
        self.action_help.setTextFormat(QtCore.Qt.PlainText)
        properties_layout.addWidget(self.action_help)
        self.action_help.hide()
        self.form_scroll = QtWidgets.QScrollArea()
        self.form_scroll.setWidgetResizable(True)
        properties_layout.addWidget(self.form_scroll, 1)
        self.advanced = QtWidgets.QCheckBox("Advanced JSON")
        self.advanced.toggled.connect(self._toggle_advanced)
        properties_layout.addWidget(self.advanced)
        self.props = QtWidgets.QPlainTextEdit()
        self.props.setPlaceholderText("Select a step to edit its properties")
        self.props.hide()
        properties_layout.addWidget(self.props, 1)
        self.validation = QtWidgets.QLabel()
        self.validation.setWordWrap(True)
        properties_layout.addWidget(self.validation)
        split.addWidget(self.properties)
        split.setSizes([150, 320, 340])
        layout.addWidget(split, 1)
        self.flow.currentItemChanged.connect(self.select_step)
        self.props.textChanged.connect(self.edit_properties)
        self.status = QtWidgets.QLabel()
        layout.addWidget(self.status)
        self.view_mode.setCurrentIndex(1)  # Flow is the default view.
        self.refresh_status()

    def open_pvt_editor(self):
        from .ecmc_pvt_editor import PVTEditor
        dialog = PVTEditor(self.prefix if not self.demo else "", self.axes,
                           self.protected or self._running or self._task is not None, self)
        (getattr(dialog,"exec",None) or dialog.exec_)()

    def _change_view(self,index):
        self.views.setCurrentIndex(index)
        self._rebuild_fields()
        self._refresh_graph()

    def _select_graph_step(self, slot):
        if slot is None:
            return
        for i, row in enumerate(self.steps()):
            if row["id"] == slot:
                self.flow.setCurrentRow(i)
                break

    def _refresh_graph(self):
        selected = self.current.data(QtCore.Qt.UserRole)["id"] if self.current is not None else None
        rows = self.steps()
        view = self.views.currentWidget()
        if view is self.graph:
            self.graph.set_steps(rows, self.axes, selected)
        elif view is self.workflow:
            self.workflow.set_steps(rows, self.axes, selected)
        # The list or graph may have been rebuilt; invalidate the cached
        # highlight. A saved local file is not necessarily the IOC table.
        self._highlight_key = None
        if (self.edit_mode.isChecked() or self.dirty or self._baseline is None
                or self._revision_live != self._baseline[1] or rows != self._baseline[2]):
            self.highlight_execution(None)

    def _edit_mode_changed(self, enabled):
        # Clear both node and edge colours; the next monitor tick restores
        # live highlighting only when Edit mode is disabled.
        self.highlight_execution(None)
        self.refresh_status()

    def _local_edit_enabled(self):
        return self.edit_mode.isChecked() and self._task is None

    def set_write_protected(self, protected):
        self.protected = bool(protected)
        self.refresh_status()

    def refresh_status(self):
        rows = self.steps()
        for i, row in enumerate(rows):
            self.label(self.flow.item(i), row, rows)
        self._refresh_graph()
        # Called by local edits/selection or explicit IOC operations, not by
        # the periodic monitor. A draft change invalidates the control cache.
        self._last_control_state = None
        self._refresh_live_status()

    def _refresh_live_status(self):
        text = (f"{self.prefix} | {self.flow.count()} steps | "
                + ("Unsaved changes" if self.dirty else "Saved / unchanged")
                + " | " + self._live_status
                + (" | " + self._file_status if self._file_status else ""))
        if self.status.text() != text:
            self.status.setText(text)
        state = (self.sequence_id, self.sequence_pv_prefix, self.demo, self.protected,
                 self._task is not None, self._file_task is not None,
                 self._baseline[1] if self._baseline is not None else None,
                 self._revision_live, self._running, self._compile_busy,
                 self._valid, self._armed, self.dirty, self.edit_mode.isChecked())
        if state == self._last_control_state:
            return
        self._last_control_state = state
        connected = self.sequence_id is not None and bool(self.sequence_pv_prefix) and not self.demo
        available = connected and self._task is None
        synced = self._baseline is not None and self._revision_live == self._baseline[1]
        matches = synced and not self.dirty and self.steps() == self._baseline[2]
        for name, button in self.online_buttons.items():
            allowed = available and (name == 'Read IOC' or (not self.protected and (name == 'Stop' or (synced and not self._running and not self._compile_busy))))
            if name in ('Compile', 'Arm', 'Start', 'Reset'):
                allowed = allowed and matches
            if name == 'Arm': allowed = allowed and self._valid
            if name == 'Start': allowed = allowed and self._valid and self._armed
            button.setEnabled(bool(allowed))
        editing = self._local_edit_enabled()
        self.save_button.setEnabled(self._file_task is None)
        self.edit_mode.setEnabled(self._task is None)
        self.follow.setEnabled(not self.edit_mode.isChecked())
        for button in self.edit_buttons.values():
            button.setEnabled(editing)
        self.library.setEnabled(editing)
        self.flow.setDragEnabled(editing)
        self.flow.setAcceptDrops(editing)
        self.props.setReadOnly(not editing)
        self.form_scroll.setEnabled(editing)
        self.action_combo.setEnabled(self.current is not None and editing and not (self.view_mode.currentIndex() != 2 and self.step_title.text() == 'If condition'))

    def online_action(self, title):
        if not self.online_buttons[title].isEnabled():
            return
        if title == 'Read IOC':
            if self.dirty and QtWidgets.QMessageBox.question(self, title, 'Discard local edits?') != QtWidgets.QMessageBox.Yes:
                return
            operation = lambda io: io.read_table()
        elif title == 'Apply':
            if self.props.styleSheet() or self._invalid_fields:
                QtWidgets.QMessageBox.warning(self, title, 'Correct invalid step properties first.')
                return
            if QtWidgets.QMessageBox.question(self, title, 'Replace IOC sequence configuration? This does not start motion.') != QtWidgets.QMessageBox.Yes:
                return
            capacity, revision, baseline = self._baseline
            steps = self.steps()
            try:
                validate_execution_order(steps, capacity)
            except ValueError as ex:
                QtWidgets.QMessageBox.warning(self, title, str(ex))
                return
            operation = lambda io: io.apply(steps, baseline, capacity, revision)
        else:
            if title == 'Start' and QtWidgets.QMessageBox.question(self, title, 'Start the armed sequence? Motion may occur.') != QtWidgets.QMessageBox.Yes:
                return
            revision = self._baseline[1] if self._baseline else None
            operation = lambda io: io.command(title, revision)
        task = SequenceTask(self.sequence_pv_prefix, operation)
        self._task = task
        if title == "Start":
            self.edit_mode.setChecked(False)
        task.signals.finished.connect(lambda result, error: self._online_done(title, result, error))
        self.refresh_status()
        QtCore.QThreadPool.globalInstance().start(task)

    def _online_done(self, title, result, error):
        self._task = None
        if error:
            if title == 'Apply': self._baseline = None
            if title == "Start" and not self._running: self.edit_mode.setChecked(True)
            QtWidgets.QMessageBox.warning(self, title, error)
        elif title in ('Read IOC', 'Apply'):
            self._baseline = result
            self.flow.clear()
            for step in result[2]: self.insert(step, self.flow.count())
            self.dirty = False
            self._revision_live = result[1]
        self.refresh_status()

    def showEvent(self, event):
        super().showEvent(event)
        if self.sequence_id is None or self.demo:
            return
        # Do not guess a record prefix for a custom-configured sequence.
        base = self.sequence_pv_prefix
        if not base:
            self._live_status = "No sequence PV prefix"
            self.refresh_status()
            return
        from ecmc_pv_subscriptions import shared_subscriptions
        try:
            for suffix in ("Running", "StepIndex", "State", "ErrorText", "CfgRevision", "Valid", "Armed", "CompileBusy", "ElapsedMs"):
                self._monitors[suffix] = shared_subscriptions.acquire(base + suffix)
        except Exception:
            self._release_execution()
            self._live_status = "Monitor unavailable"
            self.refresh_status()
            return
        self._live_timer.start()
        self.refresh_status()
        if not self._attempted_read:
            self._attempted_read = True
            self.online_action("Read IOC")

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
            self._revision_live = None
            self.highlight_execution(None)
            self._live_status = "Execution monitor disconnected"
            self._refresh_live_status()
            return
        was_running = self._running
        self._running = running
        self._revision_live = values.get("CfgRevision")
        self._valid = values.get("Valid") == 1
        self._armed = values.get("Armed") == 1
        self._compile_busy = values.get("CompileBusy") != 0
        state = values.get("State")
        previous_state, self._last_state = self._last_state, state
        # Switch to monitoring when an external start is observed, unless a
        # local draft is already being edited. Permit explicit Edit mode
        # during execution; only the draft is affected, never the IOC table.
        if running and not was_running and not self.dirty and not self._invalid_fields and not self.props.styleSheet():
            self.edit_mode.setChecked(False)
        elif not running and state in (0, 3, 5) and (was_running or previous_state != state):
            self.edit_mode.setChecked(True)
        state_name = {0:"Idle",1:"Armed",2:"Running",3:"Done",4:"Error",5:"Stopped"}.get(state, str(state))
        self._live_status = f"{state_name} | Step: {index} | {values.get('ElapsedMs')} ms"
        if state == 4 and values.get("ErrorText") is not None:
            self._live_status += " | " + waveform_text(values["ErrorText"])
        if self._baseline is not None and self._revision_live != self._baseline[1]:
            self._live_status += " | IOC configuration changed"
        if running:
            self._live_status += " | Running"
        self.highlight_execution(index if running or state == 4 else None, error=state == 4)
        self._refresh_live_status()

    def highlight_execution(self, step_id, error=False):
        # Only highlight the observed active step; branches can skip any ID.
        # A local draft is not necessarily the sequence running on the IOC.
        if (self.edit_mode.isChecked() or self.dirty or self._baseline is None
                or self._revision_live != self._baseline[1]):
            step_id = None
        if step_id is not None and self.steps() != self._baseline[2]:
            step_id = None
        key = (step_id, bool(error) if step_id is not None else False)
        if key == self._highlight_key:
            return
        self._highlight_key = key
        active = None
        for i in range(self.flow.count()):
            item = self.flow.item(i)
            match = step_id is not None and item.data(QtCore.Qt.UserRole)["id"] == step_id
            item.setBackground(QtGui.QBrush(QtGui.QColor("#f3b1b1" if error else "#b5ebbd")) if match else QtGui.QBrush())
            item.setForeground(QtGui.QBrush(QtGui.QColor("#173b20")) if match else QtGui.QBrush())
            if match:
                active = item
        if self.views.currentWidget() is self.graph:
            self.graph.set_execution(step_id if active is not None else None, key[1], self.follow.isChecked())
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

    def label(self, item, step, rows=None):
        detail = step_summary(step, self.axes)
        if step["Action"] == 19:
            detail = "Goto " + named_target(self.steps() if rows is None else rows, field_value(step, SCHEMA[19][0]), self.axes)
        item.setText(f"{step['id']:03d}  {step.get('Name', '') or detail}"
                     + (f" — {detail}" if step.get("Name") and step["Name"] != detail else "")
                     + ("" if step["Enable"] else " [disabled]"))

    def _capacity(self):
        return self._baseline[0] if self._baseline is not None else 256

    def _editing_ready(self):
        return self._local_edit_enabled() and not self._invalid_fields and not self.props.styleSheet()

    def _replace_draft(self, rows, selected):
        self.flow.clear()
        for row in rows:
            self.insert(row, self.flow.count())
        if 0 <= selected < self.flow.count():
            self.flow.setCurrentRow(selected)
        self.dirty = True
        self.refresh_status()

    def _commit_order(self, rows, selected):
        try:
            # Remapping happens exclusively during the local editing operation.
            # Incomplete/missing referenced slots are rejected rather than
            # silently redirected to an unrelated step.
            rows = remap_order(rows, self._capacity())
        except (ValueError, TypeError) as ex:
            self.validation.setText(str(ex))
            return False
        self._replace_draft(rows, selected)
        return True

    def reorder_step(self, source, insertion):
        if not self._editing_ready():
            return False
        rows = self.steps()
        if not 0 <= source < len(rows) or not 0 <= insertion <= len(rows):
            return False
        target = insertion - int(insertion > source)
        if source == target:
            return False
        rows.insert(target, rows.pop(source))
        return self._commit_order(rows, target)

    def _insert_draft(self, step, index):
        if not self._editing_ready():
            return False
        rows = self.steps()
        used = {row["id"] for row in rows}
        slot = next((i for i in range(self._capacity())
                     if i not in used and not incoming_references(rows, i)), None)
        if slot is None:
            self.validation.setText("No free unreferenced step ID within sequence capacity.")
            return False
        # Prefer appending at the highest free ID to keep existing slots
        # stable when adding at the end.
        last = max(used, default=-1) + 1
        if last < self._capacity() and not incoming_references(rows, last):
            slot = last
        row = dict(step, id=slot)
        rows.insert(index, row)
        return self._commit_order(rows, index)

    def _flow_structure(self):
        protected, forbidden, scopes = set(), set(), {}
        def visit(blocks, scope=()):
            for block in blocks:
                i = block["index"]
                scopes[i] = scope
                if block["kind"] == "if":
                    protected.update((i,block["skip"],block["end"]))
                    # Keep branch entry targets anchored to their existing rows.
                    protected.update((block["then"][0]["index"],block["otherwise"][0]["index"]))
                    forbidden.update((block["then"][0]["index"],block["otherwise"][0]["index"]))
                    visit(block["then"],scope+((i,"then"),))
                    visit(block["otherwise"],scope+((i,"else"),))
                    scopes[block["skip"]] = scope+((i,"then"),)
                    scopes[block["end"]] = scope+((i,"else"),)
        visit(workflow_blocks(self.steps()))
        return protected, forbidden, scopes

    def can_drag_flow_slot(self,slot):
        rows = self.steps()
        source = next((i for i,r in enumerate(rows) if r["id"]==slot),-1)
        protected,_,_ = self._flow_structure()
        return self._editing_ready() and source >= 0 and source not in protected

    def can_flow_drop(self,source,index):
        if not self._editing_ready() or not 0 <= index <= self.flow.count():
            return False
        protected,forbidden,scopes = self._flow_structure()
        if index in forbidden:
            return False
        if source[0]=="library":
            action = source[1]
            if action == IF_ELSE:
                return self.flow.count() + 5 <= self._capacity()
            return isinstance(action, int) and 0 <= action < len(ACTIONS) and self.flow.count()<self._capacity()
        rows = self.steps()
        i = next((i for i,r in enumerate(rows) if r["id"]==source[1]),-1)
        # Moving across branch boundaries changes conditional membership.
        # Require an explicit insert instead of silently changing membership.
        return (i >= 0 and i not in protected and index not in (i,i+1)
                and scopes.get(i,())==scopes.get(index,()))

    def flow_drop(self,source,index):
        if not self.can_flow_drop(source,index):
            return False
        if source[0]=="library":
            return self._insert_library_action(source[1], index)
        i = next(i for i,r in enumerate(self.steps()) if r["id"]==source[1])
        return self.reorder_step(i,index)

    def _workflow_insertion(self):
        if self.view_mode.currentIndex() == 2:
            return self.flow.currentRow()+1 if self.flow.currentRow() >= 0 else self.flow.count()
        item = self.workflow.currentItem() if self.view_mode.currentIndex() == 0 else None
        if item is not None:
            index = item.data(0,QtCore.Qt.UserRole+1)
            if index is not None:
                return index
        selected = self.flow.currentRow()
        def find(blocks):
            for block in blocks:
                if block["kind"] == "if":
                    if block["index"] == selected:
                        return block["end"]+1
                    nested = find(block["then"]+block["otherwise"])
                    if nested is not None:
                        return nested
            return None
        after = find(workflow_blocks(self.steps()))
        return after if after is not None else selected+1 if selected >= 0 else self.flow.count()

    def library_action(self):
        item = self.library.currentItem()
        return item.data(QtCore.Qt.UserRole) if item is not None else None

    def _insert_library_action(self, action, index):
        if action == IF_ELSE:
            return self.add_if_else(index=index)
        if not isinstance(action, int) or not 0 <= action < len(ACTIONS):
            return False
        return self._insert_draft(dict(new_step(action), Enable=1), index)

    def add_step(self, checked=False, index=None):
        return self._insert_library_action(self.library_action(),
                                           self._workflow_insertion() if index is None else index)

    def add_if_else(self, checked=False, index=None):
        if not self._editing_ready():
            return False
        if index is None:
            index = self._workflow_insertion()
        try:
            rows = insert_if_else(self.steps(), index, self._capacity())
        except (ValueError, TypeError) as ex:
            self.validation.setText(str(ex))
            return False
        self._replace_draft(rows, index)
        self.validation.setText("Choose a condition. Select a Then or Else action to edit it; right-click a branch to add more actions.")
        return True

    def _toggle_advanced(self, enabled):
        self.props.setVisible(enabled)
        self.form_scroll.setVisible(not enabled)
        self.action_combo.setVisible(not enabled)
        if not enabled and self.props.styleSheet():
            self._sync_json()
        if enabled and self._invalid_fields:
            self._rebuild_fields()

    def _sync_json(self):
        self.props.setStyleSheet("")
        self.props.blockSignals(True)
        self.props.setPlainText(json.dumps(self.current.data(QtCore.Qt.UserRole), indent=2) if self.current else "")
        self.props.blockSignals(False)

    def select_step(self, item, previous=None):
        self.current = item
        self._sync_json()
        self._rebuild_fields()
        self._refresh_graph()

    def _rebuild_fields(self):
        self._field_widgets = {}
        self._invalid_fields.clear()
        self.validation.clear()
        body = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(body)
        self.form_scroll.setWidget(body)
        self.action_combo.blockSignals(True)
        self.action_combo.setCurrentIndex(self.current.data(QtCore.Qt.UserRole)["Action"] if self.current else -1)
        self.action_combo.blockSignals(False)
        self.action_combo.setEnabled(self.current is not None and self._local_edit_enabled())
        if self.current is None:
            self.step_title.setText("Select or add a step")
            self.action_help.hide()
            return
        step = self.current.data(QtCore.Qt.UserRole)
        self.step_title.setText(f"Step {step['id']}")
        self.action_help.setText(action_help(step))
        self.action_help.show()
        id_edit = QtWidgets.QLineEdit(str(step["id"]))
        id_edit.setToolTip("Change the execution slot; branch and goto references follow the step.")
        id_edit.editingFinished.connect(lambda w=id_edit: self._rename_id(w))
        self._field_widgets["id"] = id_edit
        form.addRow("Step ID", id_edit)
        simple = self.view_mode.currentIndex() != 2
        id_edit.setVisible(not simple)
        id_label = form.labelForField(id_edit)
        if id_label is not None:
            id_label.setVisible(not simple)
        structured_if = False
        def contains(blocks):
            for block in blocks:
                if block["kind"] == "if":
                    if block["index"] == self.flow.currentRow() or contains(block["then"]+block["otherwise"]):
                        return True
            return False
        structured_if = simple and contains(workflow_blocks(self.steps()))
        if structured_if:
            self.action_help.setText("Evaluates the condition once. Only the selected Then or Else path executes; both paths normally continue after the conditional.")
            self.step_title.setText("If condition")
            self.action_combo.setEnabled(False)
        elif simple:
            self.step_title.setText("Action properties")
        for field in COMMON + SCHEMA[step["Action"]]:
            if structured_if and field[2] in ("target","optional_target"):
                continue
            key, label, kind, default = field
            value = field_value(step, field)
            if kind == "bool":
                widget = QtWidgets.QCheckBox()
                widget.setChecked(str(value) not in ("", "0", "0.0"))
                widget.toggled.connect(lambda v, f=field: self._edit_field(f, v))
            elif kind == "profile":
                widget = QtWidgets.QComboBox()
                widget.addItem("asyn ProfileMove", "")
                for profile in range(32):
                    widget.addItem(f"Profile {profile}", str(profile))
                ix = widget.findData(str(value))
                if ix < 0:
                    widget.addItem(f"Invalid profile {value}", str(value))
                    ix = widget.count()-1
                widget.setCurrentIndex(ix)
                widget.activated.connect(lambda i, w=widget, f=field: self._edit_field(f, w.itemData(i)))
            elif kind in ("target", "optional_target"):
                widget = QtWidgets.QComboBox()
                widget.setEditable(False)
                if kind == "optional_target":
                    widget.addItem("Next enabled step", "")
                else:
                    widget.addItem("Select destination…", None)
                for candidate in self.steps():
                    if candidate["Enable"]:
                        target = str(candidate["id"])
                        widget.addItem(f"{target_caption(candidate, self.axes)} [#{target}]", target)
                ix = widget.findData("" if kind == "optional_target" and str(value) == "-1" else str(value))
                if ix < 0:
                    if str(value):
                        widget.addItem(f"Invalid destination [#{value}]", str(value))
                        ix = widget.count()-1
                    else:
                        ix = 0
                widget.setCurrentIndex(ix)
                widget.activated.connect(lambda i, w=widget, f=field: self._edit_field(f, w.itemData(i)) if w.itemData(i) is not None else None)
            elif key == "arg:item":
                widget = QtWidgets.QComboBox()
                widget.setEditable(True)
                widget.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
                choices = dict(self.data_items)
                if step["Action"] in (11, 13):
                    choices = {"soft": "Software trigger", **choices}
                for descriptor, description in sorted(choices.items()):
                    widget.addItem(descriptor, descriptor)
                    widget.setItemData(widget.count() - 1, description, QtCore.Qt.ToolTipRole)
                widget.setCurrentIndex(-1)
                widget.setEditText(str(value))
                widget.setToolTip("Suggestions from configured axes and slave types; custom items and integer bit selectors (e.g. ec0.s2.value.0) can be typed. IOC Compile validates the actual item and access.")
                completer = widget.completer()
                if completer is not None:
                    completer.setCaseSensitivity(QtCore.Qt.CaseInsensitive)
                    completer.setFilterMode(QtCore.Qt.MatchContains)
                    completer.setCompletionMode(QtWidgets.QCompleter.PopupCompletion)
                widget.activated.connect(lambda i, w=widget, f=field: self._edit_field(f, w.itemData(i)))
                widget.lineEdit().editingFinished.connect(lambda w=widget, f=field: self._edit_field(f, w.currentText().strip()))
            elif kind in ("axis", "sequence", "op"):
                widget = QtWidgets.QComboBox()
                choices = self.axes if kind == "axis" else self.sequences if kind == "sequence" else {
                    "eq": "Equal", "ne": "Not equal", "gt": "Greater than",
                    "gte": "Greater or equal", "lt": "Less than", "lte": "Less or equal"}
                widget.setEditable(True)
                for k, name in choices.items():
                    widget.addItem(f"{k} — {name}", k)
                ix = widget.findData(str(value))
                if ix >= 0:
                    widget.setCurrentIndex(ix)
                else:
                    widget.setEditText(str(value))
                widget.activated.connect(lambda i, w=widget, f=field: self._edit_field(f, w.itemData(i)))
                widget.lineEdit().editingFinished.connect(lambda w=widget, f=field: self._edit_field(f, w.currentData() if w.currentIndex() >= 0 and w.currentText() == w.itemText(w.currentIndex()) else w.currentText()))
            else:
                widget = QtWidgets.QLineEdit(str(value))
                widget.editingFinished.connect(lambda w=widget, f=field: self._edit_field(f, w.text()))
            if key in FIELD_HELP and not widget.toolTip():
                widget.setToolTip(FIELD_HELP[key])
            self._field_widgets[key] = widget
            form.addRow(label, widget)
        self._refresh_motion_default_fields(step)

    def _refresh_motion_default_fields(self, step):
        if step["Action"] not in (4, 5, 14):
            return
        defaults = arg_value(step, "defaults") == "1"
        for key in ("Velocity", "Acceleration", "Deceleration"):
            if key in self._field_widgets:
                self._field_widgets[key].setEnabled(not defaults)
        if "arg:reverse" in self._field_widgets:
            self._field_widgets["arg:reverse"].setEnabled(defaults)

    def _rename_id(self, widget):
        if self.current is None or not self._local_edit_enabled():
            return
        if widget is not self._field_widgets.get("id"):
            return
        old_id = self.current.data(QtCore.Qt.UserRole)["id"]
        try:
            new_id = int(widget.text())
            capacity = self._baseline[0] if self._baseline is not None else 256
            steps = self.steps()
            if new_id != old_id:
                if [s["id"] for s in steps] != sorted(s["id"] for s in steps):
                    raise ValueError("Step IDs must be in ascending execution order.")
                rows = rename_step_id(steps, old_id, new_id, capacity)
        except (ValueError, TypeError) as ex:
            self._invalid_fields.add("id")
            widget.setStyleSheet("border: 1px solid red")
            self.validation.setText(str(ex))
            return
        self._invalid_fields.discard("id")
        widget.setStyleSheet("")
        if not self._invalid_fields:
            self.validation.clear()
        if new_id == old_id:
            return
        # Do not rebuild the form while its editingFinished signal is running.
        # Update items in place, then sort by their zero-padded ID label.
        by_id = {row["id"]: row for row in rows}
        for i in range(self.flow.count()):
            item = self.flow.item(i)
            slot = item.data(QtCore.Qt.UserRole)["id"]
            row = by_id[new_id if slot == old_id else slot]
            item.setData(QtCore.Qt.UserRole, row)
            self.label(item, row)
        self.flow.sortItems()
        self.step_title.setText(f"Step {new_id}")
        self.dirty = True
        self._sync_json()
        self.refresh_status()
        # Refresh any self-reference fields after the signal returns.
        current = self.current
        QtCore.QTimer.singleShot(0, lambda: self._rebuild_fields() if self.current is current else None)

    def _change_action(self, action):
        if self.view_mode.currentIndex() != 2 and self.step_title.text() == 'If condition':
            return
        if self.current is None or action < 0 or not self._local_edit_enabled():
            return
        old = self.current.data(QtCore.Qt.UserRole)
        if action == old["Action"]:
            return
        self._store_step(change_action(old, action))
        self._rebuild_fields()

    def _edit_field(self, field, value):
        if self.current is None or not self._local_edit_enabled():
            return
        key = field[0]
        widget = self._field_widgets.get(key)
        try:
            old = self.current.data(QtCore.Qt.UserRole)
            missing_required = (key in ("arg:id", "arg:value")
                                and arg_value(old, key[4:], None) is None)
            if not missing_required and str(field_value(old, field)) == str(value):
                row = old
            else:
                row = edit_field(old, field, value)
        except (ValueError, TypeError, KeyError) as ex:
            self._invalid_fields.add(key)
            if widget:
                widget.setStyleSheet("border: 1px solid red")
            self.validation.setText(str(ex))
            return
        self._invalid_fields.discard(key)
        if widget:
            widget.setStyleSheet("")
        if not self._invalid_fields:
            self.validation.clear()
        if row != old:
            self._store_step(row)

    def _store_step(self, step):
        self.current.setData(QtCore.Qt.UserRole, step)
        self.label(self.current, step)
        self._refresh_motion_default_fields(step)
        if self.step_title.text() != "If condition":
            self.action_help.setText(action_help(step))
        self.dirty = True
        self._sync_json()
        self.refresh_status()

    def edit_properties(self):
        if self.current is None or not self._local_edit_enabled():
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
        self._rebuild_fields()
        self.refresh_status()

    def duplicate(self):
        if self.view_mode.currentIndex() != 2 and self.step_title.text() == 'If condition':
            self.validation.setText('Use Instructions to duplicate low-level conditional instructions.')
            return
        if self.current is None:
            return
        self._insert_draft(dict(self.current.data(QtCore.Qt.UserRole)), self.flow.currentRow()+1)

    def remove(self):
        if not self._editing_ready() or self.flow.currentRow() < 0:
            return
        if self.view_mode.currentIndex() != 2 and self.step_title.text() == "If condition":
            self.validation.setText("Use Instructions to edit or remove a complete low-level conditional.")
            return
        slot = self.current.data(QtCore.Qt.UserRole)["id"]
        references = incoming_references(self.steps(), slot)
        if references:
            self.validation.setText(f"Step {slot} is referenced by step(s) "
                                    + ", ".join(map(str, references)) + ". Change those targets before deleting.")
            return
        self.flow.takeItem(self.flow.currentRow())
        self.dirty = True
        self.refresh_status()

    def load_file(self):
        if not self._local_edit_enabled(): return
        if self.dirty and QtWidgets.QMessageBox.question(self, "Load sequence",
                "Discard unsaved local changes?") != QtWidgets.QMessageBox.Yes:
            return
        filename, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Load sequence", "", "Sequence (*.yaml *.json);;All files (*)",
                                                       options=QtWidgets.QFileDialog.DontUseNativeDialog)
        if not filename:
            return
        try:
            steps = loads(Path(filename).read_text(encoding="utf-8"))
            if [s["id"] for s in steps] != sorted(s["id"] for s in steps):
                raise ValueError("File has conflicting list order and step IDs. Resolve the order before loading.")
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "Load failed", str(ex))
            return
        self.flow.clear()
        for step in steps:
            self.insert(step, self.flow.count())
        self.dirty = False
        self.refresh_status()

    def save_file(self):
        if self._file_task is not None:
            return
        if self.props.styleSheet() or self._invalid_fields:
            QtWidgets.QMessageBox.warning(self, "Save failed", "Correct invalid step properties first.")
            return
        # Snapshot before the chooser's nested event loop. Keep live display
        # updates paused in the chooser, then write on the dedicated file pool.
        was_active = self._live_timer.isActive()
        self._live_timer.stop()
        try:
            steps = self.steps()
            if [s["id"] for s in steps] != sorted(s["id"] for s in steps):
                raise ValueError("Step IDs must be in ascending execution order")
            payload = dumps(steps)
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(
                self, "Save sequence", "sequence.yaml", "Sequence (*.yaml *.json)",
                options=QtWidgets.QFileDialog.DontUseNativeDialog)
            if not filename:
                return
            self._file_snapshot = steps
            self._file_status = "Saving file…"
            task = FileSaveTask(filename, payload)
            self._file_task = task
            task.signals.finished.connect(self._file_saved)
            self._refresh_live_status()
            file_save_pool().start(task)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "Save failed", str(ex))
        finally:
            if was_active and self.isVisible() and self._monitors:
                self._live_timer.start()

    def _file_saved(self, filename, error):
        snapshot, self._file_snapshot = self._file_snapshot, None
        self._file_task = None
        if error:
            self._file_status = "Save failed"
        else:
            self._file_status = "File saved: " + Path(filename).name
            # Neither a draft replaced during the chooser nor edits made while
            # writing should be marked saved by an older snapshot.
            if self.steps() == snapshot and not self._invalid_fields and not self.props.styleSheet():
                self.dirty = False
        self.refresh_status()
        if error:
            QtWidgets.QMessageBox.warning(self, "Save failed", error)

    def export_startup(self):
        if self.props.styleSheet() or self._invalid_fields:
            QtWidgets.QMessageBox.warning(self, "Export failed", "Correct invalid step properties first.")
            return
        sequence_id = int(self.sequence_id) if self.sequence_id is not None else 0
        prefix = self.prefix.rstrip(":") + ":"
        record_prefix = (self.sequence_pv_prefix[len(prefix):]
                         if self.sequence_pv_prefix.startswith(prefix) else f"Seq{sequence_id}-")
        record_prefix = record_prefix or f"Seq{sequence_id}-"
        try:
            commands = startup_commands(self.steps(), sequence_id, self._capacity(), record_prefix)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self, "Export failed", str(ex))
            return
        dialog = QtWidgets.QDialog(self)
        dialog.setWindowTitle("Export IOC startup commands")
        layout = QtWidgets.QVBoxLayout(dialog)
        label = QtWidgets.QLabel("Export of the current editor draft. Replace the existing sequence definition; "
                                 "do not append a duplicate ID. Empty text labels use standard defaults. "
                                 "Review before using. No motion is started.")
        label.setWordWrap(True)
        layout.addWidget(label)
        preview = QtWidgets.QPlainTextEdit(commands)
        preview.setReadOnly(True)
        layout.addWidget(preview)
        buttons = QtWidgets.QHBoxLayout()
        for title, callback in (("Copy to clipboard", lambda: QtWidgets.QApplication.clipboard().setText(commands)),
                                ("Save .cmd", lambda: save()), ("Close", dialog.accept)):
            button = QtWidgets.QPushButton(title)
            button.clicked.connect(callback)
            buttons.addWidget(button)
        def save():
            filename, _ = QtWidgets.QFileDialog.getSaveFileName(dialog, "Save startup commands",
                                                               f"sequence{sequence_id}.cmd", "IOC startup (*.cmd)",
                                                               options=QtWidgets.QFileDialog.DontUseNativeDialog)
            if filename:
                try:
                    path = Path(filename)
                    if not path.suffix:
                        path = path.with_suffix(".cmd")
                    path.write_text(commands, encoding="utf-8")
                except OSError as ex:
                    QtWidgets.QMessageBox.warning(dialog, "Save failed", str(ex))
        layout.addLayout(buttons)
        dialog.resize(850, 480)
        dialog.exec_()
