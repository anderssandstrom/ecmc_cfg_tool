import weakref
"""Native source and variable browser for compile-time PLC metadata."""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_plc_metadata import fetch_metadata, fetch_values, registered_index_at, watchable_indices, fast_sampler_source, writable_plc_name, write_plc_once, fetch_write_enabled
from ecmc_plc_demo import demo_program, demo_snapshot


class PlcHighlighter(QtGui.QSyntaxHighlighter):
    def highlightBlock(self, text):
        for pattern, color in ((r'\b(if|else|while|for|var|return|and|or|not)\b', '#7258bb'),
                               (r'\b\d+(?:\.\d+)?\b', '#287bc0'),
                               (r'//.*|#.*', '#26804b')):
            fmt = QtGui.QTextCharFormat()
            fmt.setForeground(QtGui.QColor(color))
            for match in re.finditer(pattern, text):
                self.setFormat(match.start(), match.end()-match.start(), fmt)


class PlcBrowser(QtWidgets.QWidget):
    def __init__(self, prefix, index, demo=False, on_plot=None, on_fast=None):
        super().__init__()
        self.prefix, self.index, self.demo = prefix, index, demo
        self.on_plot = on_plot
        self.on_fast = on_fast
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.future = None
        self._write_index = None
        self._write_protected = True
        self._ioc_write_enabled = None
        self._status_future = None
        self._next_status = 0.0
        self.variables = []
        self.watchable = set()
        self.values = {}
        self._fetching_values = False
        self.watched = set()
        self.page_times = {}
        self.pending_pages = []
        self.active_page = None
        self.hover_index = None
        self.hover_pos = None
        self.next_request = 0.0
        self.hover_timer = QtCore.QTimer(self)
        self.hover_timer.setSingleShot(True)
        self.hover_timer.setInterval(450)
        self.hover_timer.timeout.connect(self._read_hover)
        layout = QtWidgets.QVBoxLayout(self)
        self.refresh = QtWidgets.QPushButton('Load compiled PLC source')
        self.refresh.clicked.connect(self._load)
        header = QtWidgets.QHBoxLayout()
        header.addWidget(self.refresh, 1)
        self.write_status = QtWidgets.QLabel('PLC writes: unknown')
        self.write_status.setToolTip('IOC-wide online PLC write permission; read-only status')
        header.addWidget(self.write_status)
        layout.addLayout(header)
        self.read_values = QtWidgets.QPushButton('Refresh watch list')
        self.read_values.setEnabled(False)
        self.read_values.clicked.connect(self._load_values)
        self.status = QtWidgets.QLabel('Load source, then hover or right-click a registered variable.')
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.source = QtWidgets.QPlainTextEdit()
        self.source.setReadOnly(True)
        self.source.viewport().setMouseTracking(True)
        self.source.viewport().installEventFilter(self)
        self.source.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.source.customContextMenuRequested.connect(self._source_menu)
        self.source.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
        self.highlighter = PlcHighlighter(self.source.document())
        layout.addWidget(self.source, 2)
        source_actions = QtWidgets.QHBoxLayout()
        self.export_source = QtWidgets.QPushButton("Export source")
        self.export_source.setEnabled(False)
        self.export_source.clicked.connect(self._export_source)
        self.source.textChanged.connect(lambda: self.export_source.setEnabled(bool(self.source.toPlainText().strip())))
        source_actions.addWidget(self.export_source)
        source_actions.addStretch()
        layout.addLayout(source_actions)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText('Find a registered variable to watch')
        self.search.returnPressed.connect(self._search_add)
        watch_actions = QtWidgets.QHBoxLayout()
        watch_actions.addWidget(QtWidgets.QLabel('Watch list'))
        watch_actions.addWidget(self.search, 1)
        watch_actions.addWidget(self.read_values)
        if on_fast and not demo:
            fast = QtWidgets.QPushButton('Fast capture watched…')
            fast.setToolTip('Add registered variables in the watch list to RT Fast Capture')
            fast.clicked.connect(lambda: self._fast_capture(sorted(self.watched), True))
            watch_actions.addWidget(fast)
        layout.addLayout(watch_actions)
        self.table = QtWidgets.QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(('Scope', 'Registered variable', 'Snapshot value'))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        self.table.itemSelectionChanged.connect(self._highlight_variable)
        self.table.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._variable_menu)
        layout.addWidget(self.table, 1)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(100)
        self.timer.timeout.connect(self._poll)
        self.write_status_timer = QtCore.QTimer(self)
        self.write_status_timer.setInterval(250)
        self.write_status_timer.timeout.connect(self._poll_write_status)
        if self.demo:
            self.write_status.setText('PLC writes: demo (disabled)')
        # A completed worker never calls Qt; destroying a tab cannot deliver into it.
        executor = self.executor
        weakref.finalize(self, executor.shutdown, wait=False, cancel_futures=True)

    def _load(self):
        if self.future is not None:
            return
        self.refresh.setEnabled(False)
        self.source.clear()
        self.variables = []
        self.watchable.clear()
        self.values.clear()
        self.watched.clear()
        self.page_times.clear()
        self.pending_pages.clear()
        self.hover_index = None
        self.hover_timer.stop()
        QtWidgets.QToolTip.hideText()
        self.read_values.setEnabled(False)
        self._filter()
        self.status.setText('Loading…')
        if self.demo:
            source, self.variables = demo_program()
            self.watchable = watchable_indices(source, self.variables)
            self._demo_started = time.monotonic()
            self.source.setPlainText(source)
            self._filter()
            self.status.setText('DEMO · compile-time metadata')
            self.refresh.setEnabled(True)
            self.read_values.setEnabled(False)
            return
        self.next_request = time.monotonic() + 1.1
        self.future = self.executor.submit(fetch_metadata, self.prefix, self.index)
        self.timer.start()

    def _index_at(self, pos):
        cursor = self.source.cursorForPosition(pos)
        block = cursor.block()
        # Qt cursor offsets are UTF-16; convert within the current block.
        offset = cursor.position() - block.position()
        line = block.text()
        offset = len(line.encode('utf-16-le')[:offset*2].decode('utf-16-le', errors='ignore'))
        index = registered_index_at(line, offset, self.variables)
        return index if index in self.watchable else None

    def eventFilter(self, obj, event):
        if obj is self.source.viewport():
            if event.type() == QtCore.QEvent.MouseMove:
                index = self._index_at(event.pos())
                if index != self.hover_index:
                    self.hover_timer.stop()
                    QtWidgets.QToolTip.hideText()
                    self.hover_index = index
                    if index is not None:
                        self.hover_pos = self.source.viewport().mapToGlobal(event.pos())
                        self.hover_timer.start()
            elif event.type() == QtCore.QEvent.Leave:
                self.hover_index = None
                self.hover_timer.stop()
                QtWidgets.QToolTip.hideText()
        return super().eventFilter(obj, event)

    def _show_hover(self):
        index = self.hover_index
        if index is None or index not in self.values or self.hover_pos is None:
            return
        scope, name = self.variables[index]
        QtWidgets.QToolTip.showText(self.hover_pos,
            f'{name} ({scope}) = {self.values[index]:.12g} [snapshot]', self.source)

    def _read_hover(self):
        index = self.hover_index
        if index is None or not self.isVisible():
            return
        if time.monotonic() - self.page_times.get(index//32, -100) < 2:
            self._show_hover()
        elif self.future is None and not self.pending_pages and time.monotonic() >= self.next_request:
            self._queue_page(index//32)

    def _source_menu(self, pos):
        self.hover_timer.stop()
        index = self._index_at(pos)
        menu = self.source.createStandardContextMenu()
        if index is not None:
            name = self.variables[index][1]
            menu.addSeparator()
            menu.addAction('Read ' + name, lambda: self._inspect(index))
            menu.addAction('Add to watch list', lambda: self._watch(index))
            menu.addAction('Highlight occurrences', lambda: self._highlight_variable(name))
            menu.addAction('Copy variable name', lambda: QtWidgets.QApplication.clipboard().setText(name))
            self._fast_actions(menu, index)
            self._write_action(menu, index)
        execute = getattr(menu, 'exec', None) or menu.exec_
        execute(self.source.viewport().mapToGlobal(pos))

    def _inspect(self, index):
        if index not in self.watchable:
            return
        self.hover_index = index
        self.hover_pos = QtGui.QCursor.pos()
        if index in self.values:
            self._show_hover()
        self._queue_page(index//32)

    def _watch(self, index):
        if index not in self.watchable:
            return
        self.watched.add(index)
        self._filter()
        self._queue_page(index//32)

    def _search_add(self):
        query = self.search.text().strip().casefold()
        if not query:
            return
        matches = [(i, f'{scope}: {name}') for i,(scope,name) in enumerate(self.variables)
                   if i in self.watchable and query in name.casefold()]
        if not matches:
            self.status.setText('No matching registered variable')
            return
        labels = [label for _,label in matches]
        label, ok = QtWidgets.QInputDialog.getItem(self, 'Add watch', 'Variable', labels, 0, False)
        if ok:
            self._watch(matches[labels.index(label)][0])
            self.search.clear()

    def _load_values(self):
        for page in sorted({i//32 for i in self.watched}):
            self._queue_page(page)

    def _queue_page(self, page):
        if self.demo:
            self.values.update(demo_snapshot(self.variables,page,time.monotonic()-self._demo_started))
            self.page_times[page] = time.monotonic()
            self._filter()
            self._show_hover()
            return
        if page != self.active_page and page not in self.pending_pages:
            self.pending_pages.append(page)
        self.timer.start()
        self._start_page()

    def _start_page(self):
        if not self.isVisible():
            return
        if self.future is not None or not self.pending_pages or time.monotonic() < self.next_request:
            return
        self.active_page = self.pending_pages.pop(0)
        self.next_request = time.monotonic()+1.1
        self._fetching_values = True
        self.refresh.setEnabled(False)
        self.read_values.setEnabled(False)
        self.status.setText('Requesting bounded PLC snapshot…')
        self.future = self.executor.submit(fetch_values, self.prefix, self.index, self.active_page)

    def _poll(self):
        if self.future is None:
            self._start_page()
            if self.future is None and not self.pending_pages:
                self.timer.stop()
            return
        if not self.future.done():
            return
        try:
            if self._write_index is not None:
                token = self.future.result()
                self.status.setText(f'Write applied (request {token}); refresh snapshot to read current value.')
            elif self._fetching_values:
                self.values.update({i:v for i,v in self.future.result().items() if i in self.watchable})
                self.page_times[self.active_page] = time.monotonic()
                self._filter()
                if self.hover_index is not None and self.hover_index//32 == self.active_page:
                    self._show_hover()
                self.status.setText('Snapshot received · values are not continuously updated')
            else:
                source, self.variables = self.future.result()
                self.watchable = watchable_indices(source, self.variables)
                self.source.setPlainText(source)
                self._filter()
                self.status.setText(f'{len(self.watchable)} readable variables · expression-local var declarations excluded')
        except Exception as ex:
            self.status.setText(str(ex))
        finally:
            self.future = None
            self._write_index = None
            self._fetching_values = False
            self.active_page = None
            self.refresh.setEnabled(not self.pending_pages)
            self.read_values.setEnabled(bool(self.watched) and not self.pending_pages)

    def _poll_write_status(self):
        if self.demo or not self.isVisible():
            return
        if self._status_future is not None:
            if not self._status_future.done():
                return
            try:
                self._ioc_write_enabled = self._status_future.result()
            except Exception:
                self._ioc_write_enabled = None
            self._status_future = None
            self._next_status = time.monotonic() + 2.0
            labels = {True: 'enabled', False: 'disabled', None: 'unknown'}
            self.write_status.setText('PLC writes: ' + labels[self._ioc_write_enabled])
            self.write_status.setStyleSheet({True: 'color: #26804b;', False: '', None: 'color: #b07820;'}[self._ioc_write_enabled])
        if self.future is None and self._status_future is None and time.monotonic() >= self._next_status:
            self._status_future = self.executor.submit(fetch_write_enabled, self.prefix)

    def showEvent(self, event):
        super().showEvent(event)
        if not self.demo:
            self._next_status = 0.0
            self.write_status_timer.start()

    def hideEvent(self,event):
        self.write_status_timer.stop()
        self._ioc_write_enabled = None
        self.write_status.setText('PLC writes: demo (disabled)' if self.demo else 'PLC writes: unknown')
        self.write_status.setStyleSheet('')
        self.hover_timer.stop()
        self.hover_index=None
        QtWidgets.QToolTip.hideText()
        self.pending_pages.clear()
        if self.future is None:
            self.timer.stop()
            self.refresh.setEnabled(True)
            self.read_values.setEnabled(bool(self.watched))
        super().hideEvent(event)

    def _filter(self):
        self.table.setRowCount(len(self.watched))
        for row, index in enumerate(sorted(self.watched)):
            for col, value in enumerate(self.variables[index]):
                item = QtWidgets.QTableWidgetItem(value)
                item.setData(QtCore.Qt.UserRole, index)
                self.table.setItem(row, col, item)
            value = self.values.get(index)
            self.table.setItem(row, 2, QtWidgets.QTableWidgetItem('—' if value is None else format(value,'.12g')))
        self.read_values.setEnabled(bool(self.watched) and self.future is None and not self.pending_pages)

    def _selected_variable(self):
        row = self.table.currentRow()
        item = self.table.item(row, 1) if row >= 0 else None
        return item.text() if item is not None else ""

    def _highlight_variable(self, name=None):
        name = name or self._selected_variable()
        selections = []
        if name:
            pattern = r"(?<![\w.])" + re.escape(name) + r"(?![\w.])"
            for match in re.finditer(pattern, self.source.toPlainText()):
                cursor = QtGui.QTextCursor(self.source.document())
                # Qt positions are UTF-16 offsets, unlike Python string offsets.
                source = self.source.toPlainText()
                cursor.setPosition(len(source[:match.start()].encode("utf-16-le")) // 2)
                cursor.setPosition(len(source[:match.end()].encode("utf-16-le")) // 2, QtGui.QTextCursor.KeepAnchor)
                selection = QtWidgets.QTextEdit.ExtraSelection()
                selection.cursor = cursor
                selection.format.setBackground(QtGui.QColor("#e7b94e"))
                selection.format.setForeground(QtGui.QColor("#202020"))
                selections.append(selection)
        self.source.setExtraSelections(selections)
        if selections:
            self.source.setTextCursor(selections[0].cursor)
            self.source.ensureCursorVisible()

    def _export_source(self):
        from pathlib import Path
        source = self.source.toPlainText()
        if not source.strip():
            return
        try:
            # Navigator IDs may arrive as strings; do not apply integer
            # formatting directly to the original ID in a Qt slot.
            try:
                identifier = f"{int(self.index):02d}"
            except (ValueError, TypeError):
                identifier = "source"
            self.hover_timer.stop()
            self.hover_index = None
            QtWidgets.QToolTip.hideText()
            dialog = QtWidgets.QFileDialog(self, "Export compiled PLC source")
            dialog.setOption(QtWidgets.QFileDialog.DontUseNativeDialog, True)
            dialog.setAcceptMode(QtWidgets.QFileDialog.AcceptSave)
            dialog.setFileMode(QtWidgets.QFileDialog.AnyFile)
            dialog.setNameFilter("PLC source (*.plc);;All files (*)")
            dialog.setDefaultSuffix("plc")
            dialog.selectFile(f"PLC{identifier}.plc")
            execute = getattr(dialog, "exec", None) or dialog.exec_
            if execute():
                paths = dialog.selectedFiles()
                if paths:
                    Path(paths[0]).write_text(source, encoding="utf-8")
                    self.status.setText("PLC source exported")
        except Exception as exc:
            QtWidgets.QMessageBox.warning(self, "Export failed", str(exc))

    def _variable_menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        self.table.selectRow(row)
        name = self._selected_variable()
        index = self.table.item(row,0).data(QtCore.Qt.UserRole)
        menu = QtWidgets.QMenu(self)
        menu.addAction("Remove from watch list", lambda: self._remove_watch(index))
        menu.addAction("Copy variable name", lambda: QtWidgets.QApplication.clipboard().setText(name))
        if self.on_plot and not self.demo:
            menu.addAction("Trend existing EPICS PV…", lambda: self._trend_pv(name, False))
            menu.addAction("Add existing EPICS PV to trend…", lambda: self._trend_pv(name, True))
        self._fast_actions(menu, index)
        self._write_action(menu, index)
        execute = getattr(menu, "exec", None) or menu.exec_
        execute(self.table.viewport().mapToGlobal(pos))

    def set_write_protected(self, protected):
        self._write_protected = bool(protected)

    def _write_block_reason(self, index):
        if self.demo:
            return 'Demo mode'
        if self._write_protected:
            return 'GUI write protection is active'
        if self._ioc_write_enabled is None:
            return 'PLC write interface or permission not available'
        if self._ioc_write_enabled is False:
            return 'IOC PLC writes disabled or Channel Access read-only'
        if self.future is not None and not self._fetching_values:
            return 'Another PLC operation is running'
        if index not in self.watchable or not 0 <= index < len(self.variables) or not writable_plc_name(*self.variables[index]):
            return 'Variable is not writable'
        return ''

    def _can_write(self, index):
        return not self._write_block_reason(index)

    def _write_action(self, menu, index):
        if self.demo or index not in self.watchable or not 0 <= index < len(self.variables):
            return
        if not writable_plc_name(*self.variables[index]):
            return
        action = menu.addAction("Write value once…", lambda: self._write_once(index))
        reason = self._write_block_reason(index)
        action.setEnabled(not reason)
        if reason:
            action.setText('Write value once… (' + reason + ')')

    def _write_once(self, index):
        import math
        if not self._can_write(index):
            return
        scope, name = self.variables[index]
        old = self.values.get(index)
        snapshot = "unavailable" if old is None else format(old, ".12g")
        text, ok = QtWidgets.QInputDialog.getText(
            self, "Write PLC value once",
            f"{self.prefix} / PLC {self.index} / {scope}: {name}\n"
            f"Last snapshot: {snapshot}\nNew numeric value:")
        if not ok:
            return
        try:
            value = float(text)
            if not math.isfinite(value):
                raise ValueError()
        except ValueError:
            QtWidgets.QMessageBox.warning(self, "Invalid value", "Enter a finite number.")
            return
        answer = QtWidgets.QMessageBox.question(
            self, "Confirm one-shot PLC write",
            f"Write {value:.17g} to {self.prefix} / PLC {self.index} / {name}?\n\n"
            "This can affect machine behavior. The PLC may overwrite the value "
            "on its next execution. The IOC must explicitly allow online writes.",
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No)
        if answer != QtWidgets.QMessageBox.Yes or not self._can_write(index):
            return
        self.hover_timer.stop()
        self.pending_pages.clear()
        # A hover snapshot is read-only. Let it finish before submitting a write.
        # Never overwrite its future or enqueue a write behind an unconfirmed write.
        if self.future is not None:
            self.status.setText('PLC snapshot in progress; retry Write once after it finishes.')
            return
        self.values.pop(index, None)
        self.page_times.pop(index//32, None)
        self._filter()
        self._write_index = index
        self.refresh.setEnabled(False)
        self.read_values.setEnabled(False)
        self.status.setText("Submitting one-shot write; awaiting RT acknowledgement…")
        self.future = self.executor.submit(write_plc_once, self.prefix, self.index,
                                           scope, name, value)
        self.timer.start()

    def _remove_watch(self, index):
        self.watched.discard(index)
        self._filter()

    def _trend_pv(self, name, add):
        pv, ok = QtWidgets.QInputDialog.getText(self, "Existing EPICS PV",
            "Full PV name for " + name + " (no PLC sampling):")
        if ok and re.fullmatch(r"[A-Za-z0-9_:.\\-]+", pv.strip()):
            self.on_plot([pv.strip()], add=add)


    def _fast_source(self, index):
        if index not in self.watchable or not 0 <= index < len(self.variables):
            return None
        scope, name = self.variables[index]
        return fast_sampler_source(self.index, scope, name)

    def _fast_actions(self, menu, index):
        if self.demo or not self.on_fast or not self._fast_source(index):
            return
        menu.addSeparator()
        menu.addAction("Open Fast Capture", lambda: self._fast_capture([index], False))
        menu.addAction("Add to Fast Capture…", lambda: self._fast_capture([index], True))

    def _fast_capture(self, indices, add):
        if self.demo or not self.on_fast:
            return
        sources = list(dict.fromkeys(source for index in indices
                                    if (source := self._fast_source(index))))
        if not sources:
            self.status.setText("No supported registered scalar variables selected")
            return
        if len(sources) > 32:
            self.status.setText("Fast Capture supports at most 32 sources; reduce the watch list")
            return
        self.on_fast(self.prefix, sources, add=add)
