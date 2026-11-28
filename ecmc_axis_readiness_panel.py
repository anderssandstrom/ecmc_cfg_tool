"""Live explanation of axis readiness from existing monitor samples."""
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_axis_readiness import diagnose

class AxisReadiness(QtWidgets.QWidget):
    def __init__(self,base,native,on_plot=None):
        super().__init__()
        self.base,self.native,self.on_plot=base,native,on_plot
        self.rows=[]
        self.visible_rows=[]
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4,4,4,4)
        layout.setSpacing(3)
        header=QtWidgets.QHBoxLayout()
        self.summary=QtWidgets.QLabel("Waiting for samples")
        self.summary.setWordWrap(True)
        header.addWidget(self.summary,1)
        self.show_all=QtWidgets.QCheckBox("All checks")
        self.show_all.toggled.connect(self._populate)
        header.addWidget(self.show_all)
        layout.addLayout(header)
        self.table=QtWidgets.QTableWidget(0,3)
        self.table.setHorizontalHeaderLabels(("Status","Check","Explanation"))
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(max(23,self.fontMetrics().height()+5))
        self.table.horizontalHeader().setSectionResizeMode(0,QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1,QtWidgets.QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2,QtWidgets.QHeaderView.Stretch)
        layout.addWidget(self.table,1)
        footer=QtWidgets.QHBoxLayout()
        if on_plot:
            button=QtWidgets.QPushButton("Trend selected")
            button.clicked.connect(self._trend)
            footer.addWidget(button)
        note=QtWidgets.QLabel("Diagnostic checks only")
        note.setToolTip("Observed conditions only, not a safety assessment or proof that motion is permitted.")
        footer.addWidget(note)
        footer.addStretch()
        layout.addLayout(footer)

    def _trend(self):
        row=self.table.currentRow()
        if self.on_plot and 0<=row<len(self.visible_rows):
            self.on_plot([self.base+k for k in self.visible_rows[row][3] if k!="-MsgTxt"])

    def update_samples(self,samples):
        rows=diagnose(samples,self.native)
        if rows==self.rows:return
        self.rows=rows
        self._populate()

    def _populate(self,*_):
        order={"Error":0,"Blocked":1,"Unknown":2,"Warning":3,"Inactive":4,"Active":5,"Info":6,"OK":7}
        colors={"Error":"#c43c3c","Blocked":"#c43c3c","Unknown":"#89939e","Warning":"#b7791f","Inactive":"#89939e","Active":"#287bc0","OK":"#26804b"}
        counts={s:sum(r[0]==s for r in self.rows) for s in order}
        self.summary.setText(" · ".join(f"{counts[s]} {s.lower()}" for s in ("Error","Blocked","Warning","Unknown","Inactive","Active") if counts[s]) or "No reported blocking conditions")
        color="#c43c3c" if counts["Error"] or counts["Blocked"] else "#b7791f" if counts["Warning"] or counts["Unknown"] else "#26804b"
        self.summary.setStyleSheet("font-weight: bold; color: "+color)
        self.visible_rows=sorted((r for r in self.rows if self.show_all.isChecked() or r[0] not in ("OK","Info")),key=lambda r:order.get(r[0],9))
        if not self.visible_rows and self.rows:
            self.visible_rows=[("OK","No issues reported","Select All checks for details",())]
        self.table.setRowCount(len(self.visible_rows))
        for i,(level,title,detail,keys) in enumerate(self.visible_rows):
            for j,value in enumerate((level,title,detail)):
                item=QtWidgets.QTableWidgetItem(value)
                item.setToolTip(value)
                if j==0 and level in colors:
                    item.setForeground(QtGui.QColor(colors[level]))
                self.table.setItem(i,j,item)
        self.table.scrollToTop()
