"""Offscreen tests for sequence editor and Navigator integration."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import patch, Mock
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from qt_compat import QtCore, QtWidgets
from ecmc_sequence_editor import SequenceEditor, IF_ELSE, file_save_pool
from ecmc_sequence_model import ACTIONS, new_step, loads, dumps
from ecmc_ioc_navigator import IocNavigator


class SequencePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.panel = SequenceEditor("DEMO", demo=True)
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        self.app.processEvents()

    def test_save_during_triggered_motion(self):
        p = self.panel
        p.insert(dict(new_step(13), id=0, Enable=1), 0)
        p.insert(dict(new_step(4), id=1, Enable=1), 1)
        p._running = True
        p.dirty = True
        p.refresh_status()
        p._monitors = {"Running": object()}
        p._live_timer.start()
        try:
            with TemporaryDirectory() as tmp:
                path = Path(tmp) / "sequence.json"
                def choose(*args, **kwargs):
                    self.assertFalse(p._live_timer.isActive())
                    self.assertTrue(p._running)
                    return str(path), ""
                with patch.object(QtWidgets.QFileDialog, "getSaveFileName", side_effect=choose), \
                     patch.object(p, "online_action", side_effect=AssertionError("Save must not touch IOC")):
                    p.save_file()
                    file_save_pool().waitForDone(5000)
                    self.app.processEvents()
                self.assertTrue(path.exists())
                self.assertFalse(p.dirty)
                self.assertTrue(p._running)
                self.assertTrue(p._live_timer.isActive())
                self.assertFalse(p.online_buttons["Apply"].isEnabled())
                p.dirty = True
                with patch.object(QtWidgets.QFileDialog, "getSaveFileName", return_value=("", "")):
                    p.save_file()
                self.assertTrue(p.dirty)
                self.assertTrue(p._live_timer.isActive())
        finally:
            p._live_timer.stop()
            p._monitors.clear()

    def test_save_preserves_draft_replaced_during_file_chooser(self):
        p = self.panel
        p.insert(dict(new_step(9), id=0, Enable=1), 0)
        original = p.steps()
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sequence.json"
            def choose(*args, **kwargs):
                # Simulate a queued read completion inside the dialog loop.
                p.flow.clear()
                p.insert(dict(new_step(9), id=0, Enable=1, TimeoutMs=123), 0)
                p.dirty = True
                return str(path), ""
            with patch.object(QtWidgets.QFileDialog, "getSaveFileName", side_effect=choose):
                p.save_file()
                file_save_pool().waitForDone(5000)
                self.app.processEvents()
            self.assertEqual(loads(path.read_text()), original)
            self.assertEqual(p.steps()[0]["TimeoutMs"], 123)
            self.assertTrue(p.dirty)

    def test_bound_pvt_step(self):
        from sequencer.ecmc_sequence_model import dumps, loads
        from sequencer.ecmc_sequence_export import startup_commands
        p = self.panel
        p.library.setCurrentRow(next(i for i in range(p.library.count())
                                    if p.library.item(i).data(QtCore.Qt.UserRole) == 20))
        p.add_step()
        self.assertEqual(p.steps()[0]["Action"], 20)
        self.assertEqual(set(p._field_widgets), {"id", "Name", "Enable", "TimeoutMs", "arg:wait", "arg:profile"})
        p._field_widgets["TimeoutMs"].setText("10000")
        p._field_widgets["TimeoutMs"].editingFinished.emit()
        self.assertEqual(p.steps()[0]["TimeoutMs"], 10000)
        self.assertEqual(loads(dumps(p.steps())), p.steps())
        self.assertIn("SetMotionSeqStep(0,0,", startup_commands(p.steps(), 0, 32))
        self.assertIn("asyn ProfileMove", p.action_help.text())
        profile = p._field_widgets["arg:profile"]
        self.assertEqual(profile.currentData(), "")
        index = profile.findData("31")
        self.assertGreaterEqual(index, 0)
        profile.setCurrentIndex(index)
        profile.activated.emit(index)
        self.assertIn("profile=31", p.steps()[0]["Args"])
        self.assertEqual(loads(dumps(p.steps())), p.steps())
        self.assertIn("profile=31", startup_commands(p.steps(), 0, 32))
        profile = p._field_widgets["arg:profile"]
        profile.setCurrentIndex(0)
        profile.activated.emit(0)
        self.assertNotIn("profile=", p.steps()[0]["Args"])

    def test_pvt_trigger_and_wait_steps(self):
        from sequencer.ecmc_sequence_model import dumps, loads
        from sequencer.ecmc_sequence_export import startup_commands
        p = self.panel
        p.library.setCurrentRow(next(i for i in range(p.library.count())
                                    if p.library.item(i).data(QtCore.Qt.UserRole) == 21))
        p.add_step()
        self.assertEqual(set(p._field_widgets),
                         {"id", "Name", "Enable", "Position", "Velocity", "Acceleration", "Deceleration"})
        for action in (22, 23, 24):
            p.library.setCurrentRow(next(i for i in range(p.library.count())
                                        if p.library.item(i).data(QtCore.Qt.UserRole) == action))
            p.add_step()
            self.assertEqual(set(p._field_widgets), {"id", "Name", "Enable", "TimeoutMs"})
        rows = p.steps()
        self.assertEqual([row["Action"] for row in rows], [21, 22, 23, 24])
        self.assertEqual(loads(dumps(rows)), rows)
        self.assertIn("SetMotionSeqStep(", startup_commands(rows, 0, 32))

    def test_action_help(self):
        p = self.panel
        self.assertIn("immediately",p.library.item(13).toolTip())
        p.library.setCurrentRow(13)
        p.add_step()
        self.assertIn("Wait trigger done",p.action_help.text())
        p.action_combo.setCurrentIndex(14)
        self.assertIn("axis keeps moving",p.action_help.text())

    def test_default_flow_view(self):
        self.assertEqual(self.panel.view_mode.currentText(), 'Flow')
        self.assertIs(self.panel.views.currentWidget(), self.panel.graph)

    def test_offline_edit(self):
        p = self.panel
        p.library.setCurrentRow(4)
        p.add_step()
        self.assertEqual(p.steps()[0]["Action"], 4)
        self.assertTrue(p.dirty)
        p.duplicate()
        self.assertEqual(len(p.steps()), 2)
        self.assertNotEqual(p.steps()[0]["id"], p.steps()[1]["id"])
        p.remove()
        self.assertEqual(len(p.steps()), 1)
        self.assertFalse(any(b.isEnabled() for b in p.online_buttons.values()))

    def test_action_specific_form(self):
        p = self.panel
        p.library.setCurrentRow(9)
        p.add_step()
        self.assertFalse(p.props.isVisible())
        self.assertEqual(set(p._field_widgets), {"id", "Name", "Enable", "TimeoutMs"})
        duration = p._field_widgets["TimeoutMs"]
        duration.setText("500")
        duration.editingFinished.emit()
        self.assertEqual(p.steps()[0]["TimeoutMs"], 500)
        p.action_combo.setCurrentIndex(4)
        self.assertIn("Axis", p._field_widgets)
        self.assertIn("Position", p._field_widgets)
        self.assertNotIn("arg:item", p._field_widgets)
        p.action_combo.setCurrentIndex(8)
        self.assertIn("arg:item", p._field_widgets)
        self.assertNotIn("Axis", p._field_widgets)
        p.advanced.setChecked(True)
        self.assertTrue(p.props.isVisible())

    def test_motion_defaults_and_trigger_zero(self):
        p = self.panel
        p.library.setCurrentRow(4)
        p.add_step()
        velocity = p._field_widgets["Velocity"]
        velocity.setText("7")
        velocity.editingFinished.emit()
        p._field_widgets["arg:defaults"].setChecked(True)
        self.assertIn("defaults=1", p.steps()[0]["Args"])
        for key in ("Velocity", "Acceleration", "Deceleration"):
            self.assertFalse(p._field_widgets[key].isEnabled())
        p._field_widgets["arg:defaults"].setChecked(False)
        self.assertTrue(velocity.isEnabled())
        self.assertEqual(p.steps()[0]["Velocity"], 7)
        p.action_combo.setCurrentIndex(13)
        self.assertIn("id=0", p.steps()[0]["Args"])
        count = p._field_widgets["Acceleration"]
        for value in ("100.0", "-1"):
            count.setText(value)
            count.editingFinished.emit()
            self.assertEqual(p.steps()[0]["Acceleration"], int(float(value)))
        count.setText("0")
        count.editingFinished.emit()
        self.assertIn("Acceleration", p._invalid_fields)
        item = p._field_widgets["arg:item"]
        item.setEditText("ec0.s2.value.0")
        item.lineEdit().editingFinished.emit()
        self.assertIn("item=ec0.s2.value.0", p.steps()[0]["Args"])

    def test_data_item_suggestions(self):
        p = self.panel
        p.data_items = {"ec0.s3.binaryInput01": "EL1008", "ax1.enc.actpos": "X"}
        p.library.setCurrentRow(8)
        p.add_step()
        widget = p._field_widgets["arg:item"]
        self.assertEqual(widget.findText("soft"), -1)
        self.assertGreaterEqual(widget.findText("ec0.s3.binaryInput01"), 0)
        widget.setEditText("ec0.s3.binaryInput01")
        widget.lineEdit().editingFinished.emit()
        self.assertIn("item=ec0.s3.binaryInput01", p.steps()[0]["Args"])
        widget.setEditText("custom.signal")
        widget.lineEdit().editingFinished.emit()
        self.assertIn("item=custom.signal", p.steps()[0]["Args"])
        p.action_combo.setCurrentIndex(13)
        self.assertGreaterEqual(p._field_widgets["arg:item"].findText("soft"), 0)

    def test_edit_step_id(self):
        p = self.panel
        first = p.insert(dict(new_step(9), id=1, Enable=1), 0)
        p.insert(dict(new_step(19), id=3, Enable=1, Args="target=1"), 1)
        p.flow.setCurrentItem(first)
        widget = p._field_widgets["id"]
        widget.setText("3")
        widget.editingFinished.emit()
        self.assertIn("id", p._invalid_fields)
        self.assertEqual(p.steps()[0]["id"], 1)
        widget.setText("7")
        widget.editingFinished.emit()
        self.app.processEvents()
        self.assertEqual([s["id"] for s in p.steps()], [3, 7])
        self.assertEqual(p.steps()[0]["Args"], "target=7")
        self.assertTrue(p.dirty)
        self.assertFalse(p._invalid_fields)

    def test_reorder_updates_ids_and_targets_immediately(self):
        p = self.panel
        for row in (dict(new_step(4), id=1, Enable=1),
                    dict(new_step(9), id=4, Enable=1),
                    dict(new_step(19), id=7, Enable=1, Args="target=1")):
            p.insert(row, p.flow.count())
        self.assertTrue(p.reorder_step(0, 2))
        self.assertEqual([s["id"] for s in p.steps()], [1, 4, 7])
        self.assertEqual([s["Action"] for s in p.steps()], [9, 4, 19])
        self.assertEqual(p.steps()[2]["Args"], "target=4")
        self.assertEqual(p._field_widgets["id"].text(), "4")
        p.flow.setCurrentRow(1)
        p.remove()
        self.assertEqual(len(p.steps()), 3)
        self.assertIn("referenced", p.validation.text())

    def test_insert_and_duplicate_keep_ascending_ids(self):
        p = self.panel
        p.library.setCurrentRow(9)
        p.add_step()
        p.add_step()
        p.flow.setCurrentRow(0)
        p.duplicate()
        self.assertEqual([s["id"] for s in p.steps()], [0, 1, 2])
        p.add_step(index=0)
        self.assertEqual([s["id"] for s in p.steps()], [0, 1, 2, 3])

    def test_if_else_palette_double_click_and_action_ids(self):
        p = self.panel
        palette = [p.library.item(i) for i in range(p.library.count())]
        self.assertEqual(len(palette), len(ACTIONS) + 1)
        index = next(i for i, item in enumerate(palette) if item.text() == "If / Else")
        self.assertEqual(palette[index+1].text(), "Branch item")
        self.assertEqual(palette[index+1].data(QtCore.Qt.UserRole), 18)
        self.assertEqual(palette[index+2].data(QtCore.Qt.UserRole), 19)
        self.assertEqual(p.action_combo.count(), len(ACTIONS))
        self.assertNotIn("If / Else", p.edit_buttons)
        p.library.setCurrentRow(index)
        p.library.itemDoubleClicked.emit(palette[index])
        self.assertEqual([r["Action"] for r in p.steps()], [18, 0, 19, 0, 0])
        self.assertEqual(loads(dumps(p.steps())), p.steps())
        # The remaining palette rows still use actual wire IDs, not row numbers.
        p.library.setCurrentRow(index+1)
        self.assertTrue(p.add_step())
        self.assertEqual(p.steps()[-1]["Action"], 18)

    def test_if_else_palette_flow_drop_and_capacity(self):
        p = self.panel
        p.library.setCurrentRow(next(i for i in range(p.library.count())
                                    if p.library.item(i).data(QtCore.Qt.UserRole) == IF_ELSE))
        event = Mock()
        event.source.return_value = p.library
        source = p.graph._source_slot(event)
        self.assertEqual(source, ("library", IF_ELSE))
        p._baseline = (4, 1, [])
        self.assertFalse(p.can_flow_drop(source, 0))
        self.assertFalse(p.flow_drop(source, 0))
        self.assertFalse(p.add_step())
        self.assertIn("five free step slots", p.validation.text())
        self.assertEqual(p.steps(), [])
        p._baseline = (10, 1, [])
        self.assertTrue(p.flow_drop(source, 0))
        self.assertTrue(p.flow_drop(source, 2))  # Nested in Then.
        self.assertEqual(len(p.steps()), 10)
        self.assertEqual(sum(r["Action"] == 18 for r in p.steps()), 2)
        self.assertFalse(p.can_flow_drop(source, 10))

    def test_if_else_palette_instruction_drop(self):
        p = self.panel
        p.view_mode.setCurrentIndex(2)
        p.library.setCurrentRow(next(i for i in range(p.library.count())
                                    if p.library.item(i).data(QtCore.Qt.UserRole) == IF_ELSE))
        event = Mock()
        event.source.return_value = p.library
        event.pos.return_value = QtCore.QPoint(0, 0)
        p.flow.dropEvent(event)
        event.setDropAction.assert_called_once_with(QtCore.Qt.CopyAction)
        event.accept.assert_called_once()
        self.assertEqual([r["Action"] for r in p.steps()], [18, 0, 19, 0, 0])
        self.assertEqual(p.library.count(), len(ACTIONS) + 1)

    def test_if_else_template_and_named_targets(self):
        p = self.panel
        p.view_mode.setCurrentIndex(2)
        p.add_if_else()
        rows = p.steps()
        self.assertEqual([r["Action"] for r in rows], [18,0,19,0,0])
        self.assertEqual(rows[0]["Args"], "op=eq;value=0;true_step=1;false_step=3")
        self.assertEqual(rows[2]["Args"], "target=4")
        self.assertIn("If 1 - Then", p._field_widgets["arg:true_step"].currentText())
        self.assertIn("If 1 - Else", p._field_widgets["arg:false_step"].currentText())
        p.flow.setCurrentRow(2)
        self.assertIn("If 1 - End", p._field_widgets["arg:target"].currentText())

    def test_simple_workflow_hides_generated_instructions(self):
        p = self.panel
        p.view_mode.setCurrentIndex(0)
        p.add_if_else()
        self.assertEqual(p.workflow.topLevelItemCount(), 1)
        node = p.workflow.topLevelItem(0)
        self.assertEqual(node.childCount(), 2)
        self.assertEqual(node.child(0).text(0), "THEN")
        self.assertEqual(node.child(1).text(0), "ELSE")
        self.assertNotIn("arg:true_step", p._field_widgets)
        self.assertFalse(p.action_combo.isEnabled())
        p.view_mode.setCurrentIndex(2)
        self.assertIn("arg:true_step", p._field_widgets)
        self.assertEqual(p.flow.count(), 5)

    def test_structured_flow_hides_internal_jumps(self):
        p = self.panel
        p.add_if_else()
        self.assertEqual(set(p.graph.nodes), {0,1,3})
        self.assertEqual(p.graph.aliases, {2:0,4:0})
        yes = p.graph.nodes[1][0].rect()
        no = p.graph.nodes[3][0].rect()
        self.assertLess(yes.x(),no.x())
        self.assertEqual(yes.y(),no.y())
        self.assertEqual(len(p.steps()),5)
        self.assertNotIn("arg:true_step",p._field_widgets)
        p.view_mode.setCurrentIndex(2)
        self.assertIn("arg:true_step",p._field_widgets)

    def test_flow_drop_into_both_branches(self):
        p = self.panel
        p.add_if_else()
        self.assertTrue(p.flow_drop(("library",9),2))
        self.assertTrue(p.flow_drop(("library",9),5))
        rows = p.steps()
        self.assertEqual([r["Action"] for r in rows],[18,0,9,19,0,9,0])
        self.assertEqual(len(p.graph.aliases),2)
        self.assertFalse(p.can_drag_flow_slot(rows[0]["id"]))
        self.assertFalse(p.can_flow_drop(("library",9),1))
        self.assertFalse(p.can_flow_drop(("flow",rows[2]["id"]),6))

    def test_flow_drop_reorder_plain_actions(self):
        p = self.panel
        for action in (4,9,6):
            self.assertTrue(p.flow_drop(("library",action),p.flow.count()))
        self.assertTrue(p.flow_drop(("flow",0),3))
        self.assertEqual([r["Action"] for r in p.steps()],[9,6,4])

    def test_flow_view_and_target_selection(self):
        p = self.panel
        for row in (dict(new_step(9), id=1, Enable=1),
                    dict(new_step(18), id=4, Enable=1, Args="item=foo;true_step=1"),
                    dict(new_step(9), id=7, Enable=1)):
            p.insert(row, p.flow.count())
        p.flow.setCurrentRow(1)
        p.refresh_status()
        p.view_mode.setCurrentIndex(1)
        self.assertEqual(set(p.graph.nodes), {1,4,7})
        self.assertIn((4,1), p.graph.edges)
        self.assertIn((4,7), p.graph.edges)
        self.assertGreaterEqual(p._field_widgets["arg:true_step"].findData("7"), 0)
        p._select_graph_step(7)
        self.assertEqual(p.flow.currentRow(), 2)

    def test_execution_highlight_sparse_ids(self):
        p = self.panel
        rows = [dict(new_step(4), id=1, Enable=1), dict(new_step(9), id=7, Enable=1)]
        for row in rows:
            p.insert(row, p.flow.count())
        p._baseline = (8, 12, rows)
        p._revision_live = 12
        p.edit_mode.setChecked(False)
        p.highlight_execution(7)
        self.assertEqual(p.flow.item(1).background().color().name(), "#b5ebbd")
        p.highlight_execution(1, error=True)
        self.assertEqual(p.flow.item(0).background().color().name(), "#f3b1b1")
        self.assertEqual(p.flow.item(1).background().style(), QtCore.Qt.NoBrush)
        p._revision_live = 13
        p.highlight_execution(1)
        self.assertEqual(p.flow.item(0).background().style(), QtCore.Qt.NoBrush)

    def test_edit_mode_during_running_and_after_stop(self):
        p = self.panel
        rows = [dict(new_step(9), id=0, Enable=1),
                dict(new_step(9), id=1, Enable=1)]
        for row in rows:
            p.insert(row, p.flow.count())
        p.flow.setCurrentRow(0)
        p._baseline = (8, 12, rows)
        p.sequence_id, p.sequence_pv_prefix = "0", "TEST:Seq0-"
        p.demo = False
        p.set_write_protected(False)
        values = dict(Running=1, StepIndex=1, State=2, ErrorText="",
                      CfgRevision=12, Valid=1, Armed=1, CompileBusy=0, ElapsedMs=10)

        class Monitor:
            def __init__(self, key):
                self.key = key
            def snapshot(self):
                return dict(connected=True, value=values[self.key])
            def close(self):
                pass

        p._monitors = {key: Monitor(key) for key in values}
        p._update_execution()
        self.assertFalse(p.edit_mode.isChecked())
        self.assertEqual(p.graph.active, 1)
        self.assertFalse(p.form_scroll.isEnabled())
        self.assertFalse(p.online_buttons["Apply"].isEnabled())
        self.assertTrue(p.online_buttons["Stop"].isEnabled())
        self.assertFalse(p.reorder_step(0, 2))

        p.edit_mode.setChecked(True)
        self.assertIsNone(p.graph.active)
        self.assertIsNone(p.graph.observed)
        self.assertFalse(p.follow.isEnabled())
        self.assertTrue(p.form_scroll.isEnabled())
        for index in (0, 1):
            values["StepIndex"] = index
            p._update_execution()
            self.assertIsNone(p.graph.active)
            self.assertEqual(p.flow.currentRow(), 0)
            self.assertEqual(p.flow.item(index).background().style(), QtCore.Qt.NoBrush)
        duration = p._field_widgets["TimeoutMs"]
        duration.setText("321")
        duration.editingFinished.emit()
        self.assertTrue(p.dirty)
        self.assertEqual(p.steps()[0]["TimeoutMs"], 321)
        self.assertNotEqual(p.steps(), p._baseline[2])
        for command in ("Apply", "Compile", "Arm", "Start", "Reset"):
            self.assertFalse(p.online_buttons[command].isEnabled())
        self.assertTrue(p.online_buttons["Stop"].isEnabled())

        # Normal stop restores editing even if monitoring mode was selected.
        p.edit_mode.setChecked(False)
        values.update(Running=0, State=5)
        p._update_execution()
        self.assertTrue(p.edit_mode.isChecked())
        self.assertTrue(p.form_scroll.isEnabled())
        self.assertTrue(p.online_buttons["Apply"].isEnabled())
        self.assertEqual(p.steps()[0]["TimeoutMs"], 321)
        self.assertFalse(p.online_buttons["Start"].isEnabled())

        # A disconnected monitor never makes an IOC edit safe, but a draft
        # can still be edited without losing the current selection.
        values["Running"] = None
        p._update_execution()
        self.assertTrue(p.form_scroll.isEnabled())
        self.assertFalse(p.online_buttons["Apply"].isEnabled())

    def test_live_ticks_do_not_refresh_editor_in_edit_mode(self):
        p = self.panel
        rows = [dict(new_step(9), id=i, Enable=1) for i in range(7)]
        for row in rows:
            p.insert(row, p.flow.count())
        p.flow.setCurrentRow(3)
        p._baseline = (8, 12, rows)
        p._revision_live = 12
        p.dirty = True
        values = dict(Running=1, StepIndex=0, State=2, ErrorText="",
                      CfgRevision=12, Valid=1, Armed=1, CompileBusy=0, ElapsedMs=0)

        class Monitor:
            def __init__(self, key):
                self.key = key
            def snapshot(self):
                return dict(connected=True, value=values[self.key])
            def close(self):
                pass

        p._monitors = {key: Monitor(key) for key in values}
        p.refresh_status()
        with patch.object(p, "_refresh_graph") as graph, \
             patch.object(p, "label") as label, \
             patch.object(p.graph, "set_execution") as highlight:
            for i in range(100):
                values.update(StepIndex=i % 7, ElapsedMs=i * 150)
                p._update_execution()
            graph.assert_not_called()
            label.assert_not_called()
            highlight.assert_not_called()
        self.assertEqual(p.flow.currentRow(), 3)
        self.assertIn("14850 ms", p.status.text())

    def test_save_is_nonblocking_and_preserves_new_edits(self):
        p = self.panel
        p.library.setCurrentRow(9)
        p.add_step()
        initial = p.steps()
        started, release = Event(), Event()
        write_text = Path.write_text

        def slow_write(path, payload, **kwargs):
            started.set()
            if not release.wait(5):
                raise RuntimeError("Timed out waiting for test")
            return write_text(path, payload, **kwargs)

        with TemporaryDirectory() as directory:
            filename = str(Path(directory) / "sequence.yaml")
            with patch.object(QtWidgets.QFileDialog, "getSaveFileName",
                              return_value=(filename, "")) as dialog, \
                 patch.object(Path, "write_text", slow_write):
                try:
                    p.save_file()
                    self.assertTrue(started.wait(2))
                    self.assertFalse(p.save_button.isEnabled())
                    self.assertTrue(p.form_scroll.isEnabled())
                    self.assertIn("Saving file", p.status.text())
                    self.assertTrue(dialog.call_args.kwargs["options"] &
                                    QtWidgets.QFileDialog.DontUseNativeDialog)
                    # A real queued Qt event and a local edit are serviced
                    # while the file worker is deliberately blocked.
                    heartbeat = []
                    QtCore.QTimer.singleShot(0, lambda: heartbeat.append(True))
                    self.app.processEvents()
                    self.assertEqual(heartbeat, [True])
                    self.assertIsNot(file_save_pool(), QtCore.QThreadPool.globalInstance())
                    duration = p._field_widgets["TimeoutMs"]
                    duration.setText("321")
                    duration.editingFinished.emit()
                    self.assertTrue(p.dirty)
                finally:
                    release.set()
                    file_save_pool().waitForDone(5000)
                    self.app.processEvents()
                self.assertIsNone(p._file_task)
                self.assertTrue(p.save_button.isEnabled())
                self.assertTrue(p.dirty)
                self.assertEqual(loads(Path(filename).read_text()), initial)
                self.assertEqual(p.steps()[0]["TimeoutMs"], 321)
                # A second save with no concurrent changes clears dirty.
                p.save_file()
                file_save_pool().waitForDone(5000)
                self.app.processEvents()
                self.assertFalse(p.dirty)
                self.assertEqual(loads(Path(filename).read_text()), p.steps())

    def test_failed_file_save_keeps_draft_dirty(self):
        p = self.panel
        p.library.setCurrentRow(9)
        p.add_step()
        with patch.object(QtWidgets.QFileDialog, "getSaveFileName",
                          return_value=("/not/a/valid/file.yaml", "")), \
             patch.object(Path, "write_text", side_effect=OSError("NFS unavailable")), \
             patch.object(QtWidgets.QMessageBox, "warning") as warning:
            p.save_file()
            file_save_pool().waitForDone(5000)
            self.app.processEvents()
            warning.assert_called_once()
            self.assertIn("NFS unavailable", warning.call_args.args[2])
        self.assertTrue(p.dirty)
        self.assertTrue(p.save_button.isEnabled())
        self.assertIn("Save failed", p.status.text())

    def test_edit_mode_suppresses_error_highlight_without_dirtying(self):
        p = self.panel
        rows = [dict(new_step(9), id=0, Enable=1)]
        p.insert(rows[0], 0)
        p._baseline = (8, 12, rows)
        p._revision_live = 12
        p.edit_mode.setChecked(False)
        p.highlight_execution(0, error=True)
        self.assertTrue(p.graph.error)
        self.assertEqual(p.graph.active, 0)
        p.edit_mode.setChecked(True)
        self.assertIsNone(p.graph.active)
        self.assertEqual(p.steps(), rows)
        self.assertFalse(p.dirty)

    def test_navigator_sequence_tabs(self):
        nav = IocNavigator(prefix="DEMO", demo=True)
        try:
            nav.show()
            self.app.processEvents()
            group = next(nav.tree.topLevelItem(i) for i in range(nav.tree.topLevelItemCount())
                         if nav.tree.topLevelItem(i).text(0).startswith("Sequences"))
            self.assertEqual(group.childCount(), 2)
            nav._default_action(group.child(0), 0)
            first = nav.tabs.currentWidget()
            self.assertIsInstance(first, SequenceEditor)
            self.assertEqual(first.sequence_id, "0")
            nav._default_action(group.child(0), 0)
            self.assertIs(nav.tabs.currentWidget(), first)
            nav._default_action(group.child(1), 0)
            self.assertEqual(nav.tabs.currentWidget().sequence_id, "3")
            self.assertIsNot(nav.tabs.currentWidget(), first)
        finally:
            nav.close()
            nav.deleteLater()
            self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
