"""All linked EtherCAT slaves for one axis, with role-labelled direct access."""
from qt_compat import QtCore, QtWidgets
from ecmc_compact_layout import BoundedTabWidget
from ecmc_hardware_panel import HardwarePanel


def linked_role_text(slave):
    """Display exact configured entry/bit paths; do not infer terminal channels."""
    from ecmc_axis_hardware import EC_PATH
    rows=[]
    for role in slave.get("roles",[]):
        paths=list(dict.fromkeys(str(link.get("path") or "").strip()
                    for link in slave.get("links",[]) if link.get("role")==role))
        entries=[path for path in paths if EC_PATH.match(path)]
        rows.append(role+" · "+", ".join(entries) if entries else role)
    return "\n".join(rows) or "Linked hardware"


class AxisHardwarePanel(QtWidgets.QWidget):
    def __init__(self,prefix,master,hardware,timeout=1.0,demo=False,on_plot=None,on_axis=None,axis_context=None):
        super().__init__()
        self.args=(prefix,master)
        self.kwargs=dict(timeout=timeout,demo=demo,on_plot=on_plot,on_axis=on_axis,axis_context=axis_context)
        self._protected=True
        self._panels={}
        self._slaves=[]
        grouped={}
        for slave in hardware:
            address=(int(slave.get("master",master)),int(slave["id"]))
            if address not in grouped:
                grouped[address]=dict(slave,roles=list(slave.get("roles",[])),links=list(slave.get("links",[])))
            else:
                roles=grouped[address]["roles"]
                roles.extend(r for r in slave.get("roles",[]) if r not in roles)
                links=grouped[address]["links"]
                links.extend(link for link in slave.get("links",[]) if link not in links)
        self._slaves=list(grouped.values())
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(3,3,3,3)
        layout.setSpacing(3)
        self.tabs=BoundedTabWidget()
        self.tabs.setUsesScrollButtons(True)
        layout.addWidget(self.tabs,1)
        for slave in self._slaves:
            roles=", ".join(slave.get("roles",[]))
            label=f"m{slave.get('master',master)} s{int(slave['id']):03d} · {slave.get('name','')}"
            page=QtWidgets.QWidget()
            page_layout=QtWidgets.QVBoxLayout(page)
            page_layout.setContentsMargins(0,0,0,0)
            page_layout.setSpacing(2)
            role_label=QtWidgets.QLabel(linked_role_text(slave))
            role_label.setTextFormat(QtCore.Qt.PlainText)
            role_label.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
            role_label.setToolTip("Exact configured EtherCAT link paths; role only if no path is available.")
            role_label.setWordWrap(True)
            page_layout.addWidget(role_label)
            index=self.tabs.addTab(page,label)
            self.tabs.setTabToolTip(index,label+" — "+linked_role_text(slave))
        self.tabs.currentChanged.connect(self._activate)
        self._activate(self.tabs.currentIndex())

    def _activate(self,index):
        if index<0 or index>=len(self._slaves) or index in self._panels:
            return
        panel=HardwarePanel(*self.args,[self._slaves[index]],**self.kwargs)
        panel.set_write_protected(self._protected)
        panel.write_enable.hide()
        self.tabs.widget(index).layout().addWidget(panel,1)
        self._panels[index]=panel

    def set_write_protected(self,protected):
        self._protected=bool(protected)
        for panel in self._panels.values():
            panel.set_write_protected(protected)

    def closeEvent(self,event):
        for panel in self._panels.values():
            panel.close()
        super().closeEvent(event)
