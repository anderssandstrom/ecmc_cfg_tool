"""Compare exported diagnostic discovery snapshots against current IOC."""
import json
import re
from datetime import datetime
from ecmc_incident import save_incident, _clean
from qt_compat import QtWidgets
from ecmc_engineering_compare import compare_snapshots

class SnapshotCompare(QtWidgets.QWidget):
    def __init__(self,current):
        super().__init__()
        self.current=current
        layout=QtWidgets.QVBoxLayout(self)
        note=QtWidgets.QLabel("Save or compare the last discovered IOC configuration. Refresh the IOC before saving or comparing. This is not a full axis YAML or SDO parameter comparison.")
        note.setWordWrap(True)
        layout.addWidget(note)
        button=QtWidgets.QPushButton("Load baseline JSON")
        button.clicked.connect(self._load)
        actions=QtWidgets.QHBoxLayout()
        save=QtWidgets.QPushButton("Save current snapshot…")
        save.clicked.connect(self._save)
        actions.addWidget(save)
        actions.addWidget(button)
        layout.addLayout(actions)
        self.status=QtWidgets.QLabel("No baseline loaded")
        layout.addWidget(self.status)
        self.table=QtWidgets.QTableWidget(0,5)
        self.table.setHorizontalHeaderLabels(("Group","Object / field","Baseline","Current","Change"))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(3,QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.table)
    def _save(self):
        try:
            now=self.current()
            if not isinstance(now,dict) or not now.get("prefix"):
                raise ValueError("Discover current IOC first")
            prefix=re.sub(r"[^A-Za-z0-9_.-]","_",str(now["prefix"]))
            stamp=datetime.now().strftime("%Y%m%d_%H%M%S")
            path,_=QtWidgets.QFileDialog.getSaveFileName(self,"Save current discovery snapshot",
                f"{prefix}_snapshot_{stamp}.json","JSON (*.json)")
            if not path:return
            if not path.lower().endswith(".json"):path+=".json"
            save_incident(path,_clean(now))
            self.status.setText("Snapshot saved: "+path)
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self,"Snapshot save failed",str(ex))

    def _load(self):
        path,_=QtWidgets.QFileDialog.getOpenFileName(self,"Baseline snapshot","","JSON (*.json)")
        if not path:return
        try:
            with open(path,encoding="utf-8") as f: old=json.load(f)
            if not isinstance(old,dict):raise ValueError("Expected snapshot object")
            now=self.current()
            if not now.get("prefix"):raise ValueError("Discover current IOC first")
            rows=compare_snapshots(old,now)
            self.table.setRowCount(len(rows))
            for i,(key,a,b,status) in enumerate(rows):
                for j,value in enumerate((key[0],key[1]+" / "+key[2],a,b,status)):
                    self.table.setItem(i,j,QtWidgets.QTableWidgetItem("—" if value is None else str(value)))
            self.status.setText(f"{len(rows)} differences · current IOC {now['prefix']}")
        except Exception as ex:QtWidgets.QMessageBox.warning(self,"Comparison failed",str(ex))
