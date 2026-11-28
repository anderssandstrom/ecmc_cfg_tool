"""Read-only diagnostics for the in-process shared CA subscription pool."""
import time
from qt_compat import QtCore, QtWidgets
from ecmc_pv_subscriptions import shared_subscriptions


class SubscriptionDiagnostics(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self.previous=None
        self.rows=None
        layout=QtWidgets.QVBoxLayout(self)
        self.summary=QtWidgets.QLabel("Shared CA subscriptions")
        layout.addWidget(self.summary)
        self.note=QtWidgets.QLabel("Shared pool only; direct CA clients and separate processes are not included.")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.table=QtWidgets.QTableWidget(0,3)
        self.table.setHorizontalHeaderLabels(["PV","Consumers","Connection"])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0,QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.table,1)
        self.timer=QtCore.QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self.refresh)

    def refresh(self):
        total,rows=shared_subscriptions.diagnostics()
        now=time.monotonic()
        rate=(total-self.previous[1])/(now-self.previous[0]) if self.previous and now>self.previous[0] else None
        self.previous=(now,total)
        connected=sum(row[2] for row in rows)
        consumers=sum(row[1] for row in rows)
        self.summary.setText(f"{len(rows)} unique PVs · {consumers} consumers · {connected} connected"
            + (f" · {rate:.1f} events/s" if rate is not None else ""))
        if rows==self.rows:
            return
        self.rows=rows
        self.table.setRowCount(len(rows))
        for i,(name,count,connected) in enumerate(rows):
            for j,value in enumerate((name,str(count),"Connected" if connected else "Disconnected")):
                self.table.setItem(i,j,QtWidgets.QTableWidgetItem(value))

    def showEvent(self,event):
        super().showEvent(event)
        self.previous=None
        self.refresh()
        self.timer.start()

    def hideEvent(self,event):
        self.timer.stop()
        self.previous=None
        super().hideEvent(event)

    def closeEvent(self,event):
        self.timer.stop()
        super().closeEvent(event)
