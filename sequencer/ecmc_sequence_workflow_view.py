"""Simple nested workflow tree over the exact sequence table."""
from qt_compat import QtCore, QtWidgets
from .ecmc_sequence_fields import step_summary, arg_value
from .ecmc_sequence_workflow import workflow_blocks


class WorkflowView(QtWidgets.QTreeWidget):
    def __init__(self, owner):
        super().__init__()
        self.owner = owner
        self.setHeaderHidden(True)
        self.setRootIsDecorated(True)
        self.setIndentation(18)
        self._key = None
        self._items = {}
        self.currentItemChanged.connect(self._selected)
        self.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)

    def _selected(self, item, previous):
        if item is None:
            return
        slot = item.data(0,QtCore.Qt.UserRole)
        if slot is not None:
            self.owner._select_graph_step(slot)

    def set_steps(self, rows, axes, selected):
        key = (repr(rows),repr(axes))
        if key != self._key:
            self._key = key
            self.blockSignals(True)
            self.clear()
            self._items = {}
            def add(parent, label, slot=None, insertion=None):
                item = QtWidgets.QTreeWidgetItem([label])
                if parent is None:
                    self.addTopLevelItem(item)
                else:
                    parent.addChild(item)
                item.setData(0,QtCore.Qt.UserRole,slot)
                item.setData(0,QtCore.Qt.UserRole+1,insertion)
                if slot is not None:
                    self._items[slot] = item
                return item
            def render(blocks,parent=None):
                for block in blocks:
                    row = rows[block["index"]]
                    slot = row["id"]
                    if block["kind"] == "if":
                        condition = f"{arg_value(row,'item','Choose data item')} {arg_value(row,'op','eq')} {arg_value(row,'value','0')}"
                        node = add(parent,"IF "+condition,slot)
                        yes = add(node,"THEN",insertion=block["skip"])
                        no = add(node,"ELSE",insertion=block["end"])
                        render(block["then"],yes)
                        render(block["otherwise"],no)
                    else:
                        label = step_summary(row,axes)
                        name = row["Name"]
                        if name and not name.startswith("If ") and name != label:
                            label = name+" — "+label
                        if row["Action"] == 0 and name.endswith((" - Then"," - Else")):
                            label = "Choose action…"
                        if not row["Enable"]:
                            label += " (disabled)"
                        node = add(parent,label,slot)
                        if row["Action"] in (18,19):
                            node.setToolTip(0,"Low-level jump; inspect the Flow or Instructions view.")
            render(workflow_blocks(rows))
            self.expandAll()
            self.blockSignals(False)
        if selected in self._items and self.currentItem() is not self._items[selected]:
            self.blockSignals(True)
            self.setCurrentItem(self._items[selected])
            self.blockSignals(False)

    def _menu(self,pos):
        item = self.itemAt(pos)
        if item is None:
            insertion = len(self.owner.steps())
        else:
            insertion = item.data(0,QtCore.Qt.UserRole+1)
            if insertion is None:
                slot = item.data(0,QtCore.Qt.UserRole)
                insertion = next((i+1 for i,r in enumerate(self.owner.steps()) if r["id"] == slot),len(self.owner.steps()))
                # Insert after an entire conditional, not inside its Then path.
                for block in workflow_blocks(self.owner.steps()):
                    if block["kind"] == "if" and block["index"]+1 == insertion:
                        insertion = block["end"]+1
                        break
        menu = QtWidgets.QMenu(self)
        action = menu.addAction("Add selected action")
        branch = menu.addAction("Add If / Else")
        chosen = menu.exec_(self.viewport().mapToGlobal(pos)) if hasattr(menu,"exec_") else menu.exec(self.viewport().mapToGlobal(pos))
        if chosen is action:
            self.owner.add_step(index=insertion)
        elif chosen is branch:
            self.owner.add_if_else(index=insertion)
