"""Visibility-scoped native PLC, state-machine and RT thread panels."""
import math
from qt_compat import QtCore, QtWidgets
from ecmc_native_diagnostic_spec import diagnostic_rows
from ecmc_hardware_widgets import BooleanValue, BooleanStatus, SignalValue
from ecmc_hardware_write import WriteTask, EnumTask
from ecmc_diagnostic_graphics import DiagnosticGraphic, AsynHistogram
from ecmc_storage_waveform import StorageWaveformPanel

class NativeDiagnosticPanel(QtWidgets.QWidget):
    def __init__(self,prefix,kind,object_id=None,demo=False,on_plot=None,timeout=1.0):
        super().__init__()
        self.demo,self.on_plot,self.timeout=demo,on_plot,timeout
        self.kind=kind
        self._optional=kind in ("asyn_profile","plc_profile")
        self._protected=kind=="plc_profile"
        self._names={}
        self.rows=diagnostic_rows(prefix,kind,object_id)
        self._pvs={}
        self._values={}
        self._overrides={}
        self._widgets={}
        self._tasks=set()
        self._generation=0
        self._closed=False
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6,6,6,6)
        layout.setSpacing(4)
        self.heading=QtWidgets.QLabel(f"{prefix} · {kind.replace('_',' ').title()}"+("" if object_id is None else f" {object_id}"))
        layout.addWidget(self.heading)
        top=QtWidgets.QHBoxLayout()
        self.status=QtWidgets.QLabel("Paused")
        top.addWidget(self.status)
        top.addStretch()
        self.arm=QtWidgets.QCheckBox("Enable writes")
        self.arm.setVisible(kind!="plc_profile" and any(mode in ("switch","enum") for _,_,mode in self.rows))
        self.arm.toggled.connect(self._controls)
        top.addWidget(self.arm)
        if on_plot and kind in ("thread","asyn_profile","plc_profile"):
            trend=QtWidgets.QPushButton("Trend timing")
            self.trend_button=trend
            trend.setEnabled(False)
            trend.clicked.connect(lambda: on_plot([pv for _,pv,mode in self.rows if mode in ("ns","us") and self._values.get(pv) is not None],
                                                  demo_value=self._demo_value if demo else None))
            top.addWidget(trend)
        layout.addLayout(top)
        self.graphic=(AsynHistogram() if kind=="asyn_profile" else
                      DiagnosticGraphic(kind) if kind in ("thread","state_machine") else None)
        if self.graphic is not None: layout.addWidget(self.graphic)
        if kind=="plugin":
            note=QtWidgets.QLabel("ECMCCFG exposes linked-list IDs only. Add plugin-specific PVs below for read-only monitoring and trends.")
            note.setWordWrap(True)
            layout.addWidget(note)
        grid=QtWidgets.QGridLayout()
        grid.setSpacing(4)
        for i,(label,pv,mode) in enumerate(self.rows):
            name=QtWidgets.QLabel(label)
            if mode=="switch":
                w=BooleanValue(lambda old,new,pv=pv: self._write(pv,new,"caToggleButton",old))
            elif mode in ("bool","health","alarm"):
                w=BooleanStatus("#c43c3c" if mode=="alarm" else "#26804b",
                                "Fault" if mode=="alarm" else "Yes",
                                "OK" if mode=="alarm" else "No")
            else:
                w=SignalValue("—",lambda pv=pv: self._choose_enum(pv))
            w.setToolTip(pv)
            w.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            w.customContextMenuRequested.connect(lambda pos,pv=pv,w=w:self._menu(pv,w,pos))
            grid.addWidget(name,i//2,(i%2)*2)
            grid.addWidget(w,i//2,(i%2)*2+1)
            self._widgets[pv]=(w,mode)
            self._names[pv]=name
            if self._optional:
                name.hide()
                w.hide()
        grid.setColumnStretch(1,1)
        grid.setColumnStretch(3,1)
        if self._optional:
            scroll=QtWidgets.QScrollArea()
            scroll.setWidgetResizable(True)
            body=QtWidgets.QWidget()
            body.setLayout(grid)
            scroll.setWidget(body)
            layout.addWidget(scroll,1)
        else:
            layout.addLayout(grid)
        if kind=="plugin":
            from ecmc_plugin_monitor import PluginMonitor
            layout.addWidget(PluginMonitor(prefix,demo=demo,on_plot=on_plot),1)
        elif kind=="data_storage":
            layout.addWidget(StorageWaveformPanel(f"{prefix.rstrip(':')}:DS{int(object_id):02d}-DataAct",demo=demo,timeout=timeout),1)
        else:
            layout.addStretch()
        self.timer=QtCore.QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._tick)

    def set_write_protected(self,protected):
        self._protected=protected
        if protected:
            self.arm.setChecked(False)
        self.arm.setEnabled(not protected)
        self._controls()

    def _can_write(self,pv):
        # Profiling is a diagnostic toggle, not a PLC logic or motion write.
        diagnostic_toggle=self.kind=="plc_profile" and pv.endswith("-ProfileEnable")
        armed=diagnostic_toggle or (not self._protected and self.arm.isChecked())
        return (armed and self.isVisible() and not self._tasks and not self._closed
                and self._values.get(pv) is not None)

    def _controls(self,*_):
        for pv,(w,mode) in self._widgets.items():
            if mode in ("switch","enum"):
                w.set_editable(self._can_write(pv))

    def _demo_value(self,pv):
        if pv in self._overrides:
            return self._overrides[pv]
        if self.kind=="asyn_profile":
            key=pv.split(":MCU-",1)[-1]
            if key=="AsynProfile": return 1
            if key.startswith("AsynW"):
                bucket,metric=key[5:].split("-",1)
                index=("0to9","10to19","20to49","50to79","80plus").index(bucket)
                return {"Cnt":(36,28,20,12,4)[index],"ExeAvg":20000+index*12000,
                        "ExeMax":30000+index*16000,"DispAvg":2000+index*5000,
                        "DispMax":4000+index*7000,"DispCnt":(4,20,20,12,4)[index]}.get(metric,0)
        suffix=pv.rsplit("-",1)[-1]
        return {"Desc":"Main PLC","Nam":"Master/slave","SlvGrpNam":"Slaves","MstGrpNam":"Masters",
                "StatTxt":"IDLE","StatPrvStateTxt":"IDLE","StatTrRsnTxt":"NONE",
                "DataIdAct":128,"Type":0,"Full":0,"DataAct.NELM":1024,"DataAct.NORD":1024,"PrvObjId":-1,"NxtObjId":-1,
                "ScanTime":.001,"EnaCmd":1,"ThdRTPrioOK":1,"ThdMemLocked":1,
                "ThdFrqAvg":1000,"ThdPrdMin":994000,"ThdPrdMax":1006000,
                "ThdLatMin":-3000,"ThdLatMax":6000,"ThdExeMin":25000,"ThdExeMax":48000,
                "ThdSndMin":5000,"ThdSndMax":11000}.get(suffix,0)

    def _start(self):
        if self._closed or not self.isVisible() or self.timer.isActive():
            return
        if not self.demo:
            try:
                from ecmc_pv_subscriptions import shared_subscriptions
                for _,pv,_ in self.rows:
                    if self._optional and pv != self.rows[0][1]:
                        continue
                    if pv not in self._pvs:
                        self._pvs[pv]=shared_subscriptions.acquire(pv)
            except Exception:
                self.status.setText("Channel Access unavailable")
                self._stop()
                return
        self.timer.start()
        self._tick()

    def _stop(self):
        self.timer.stop()
        for pv in self._pvs.values():
            try: pv.disconnect()
            except Exception: pass
        self._pvs.clear()
        self._values.clear()
        for w,mode in self._widgets.values():
            if isinstance(w,(BooleanValue,BooleanStatus)): w.set_value(None)
            else: w.setText("—")
        if self.graphic is not None: self.graphic.set_values({})
        self.status.setText("Paused")

    def _tick(self):
        if not self.isVisible():
            self._stop()
            return
        if self._optional and not self.demo:
            sentinel=self._pvs.get(self.rows[0][1])
            available=bool(sentinel and sentinel.snapshot().get("connected"))
            if available:
                from ecmc_pv_subscriptions import shared_subscriptions
                for _,pv,_ in self.rows[1:]:
                    if pv not in self._pvs:
                        try: self._pvs[pv]=shared_subscriptions.acquire(pv)
                        except Exception: pass
            else:
                for pv in list(self._pvs):
                    if pv != self.rows[0][1]:
                        self._pvs.pop(pv).disconnect()
        plc_unit=None
        if self.kind=="plc_profile":
            if self.demo:
                plc_unit="ns"
            elif available:
                unit_pv=self.rows[2][1]+".EGU"
                if unit_pv not in self._pvs:
                    try: self._pvs[unit_pv]=shared_subscriptions.acquire(unit_pv)
                    except Exception: pass
                unit_sub=self._pvs.get(unit_pv)
                if unit_sub:
                    unit_snapshot=unit_sub.snapshot()
                    if unit_snapshot.get("connected") and unit_snapshot.get("severity")!=3:
                        plc_unit=str(unit_snapshot.get("value") or "").strip().lower()
        count=0
        for name,(w,mode) in self._widgets.items():
            value=None
            if self.demo:
                value=self._demo_value(name)
            else:
                pv=self._pvs.get(name)
                try:
                    if pv is not None:
                        snap=pv.snapshot()
                        if snap.get("connected") and snap.get("received") is not None and snap.get("severity")!=3:
                            value=snap.get("value")
                except Exception: pass
            if self._optional:
                self._names[name].setVisible(value is not None)
                w.setVisible(value is not None)
            if self.kind=="cpp_logic" and (mode=="cpp_ms" or mode=="ns"):
                if mode=="cpp_ms":
                    preferred=self._pvs.get(name.replace("MsAct","NsAct"))
                    if self.demo or (preferred and preferred.snapshot().get("connected") and preferred.snapshot().get("received") is not None and preferred.snapshot().get("severity")!=3):
                        value=None
                self._names[name].setVisible(value is not None)
                w.setVisible(value is not None)
            self._values[name]=value
            count+=value is not None
            if isinstance(w,(BooleanValue,BooleanStatus)):
                w.set_value(value)
            else:
                text="—"
                if value is not None:
                    try:
                        if mode=="ns": text=f"{float(value)/1000:.3f} µs"
                        elif mode=="us":
                            if plc_unit in ("ns","us","µs"):
                                text=f"{float(value)/(1000 if plc_unit=='ns' else 1):.3f} µs"
                            else: text=f"{float(value):.6g} (unit unknown)"
                        elif mode=="cpp_ms": text=f"{float(value)*1000:.3f} µs"
                        elif mode=="seconds": text=f"{float(value)*1000:.3f} ms"
                        elif mode=="ms": text=f"{float(value):.6g} ms"
                        elif mode=="hz": text=f"{float(value):.2f} Hz"
                        elif mode in ("hex","error"): text=f"0x{int(value):X}"
                        elif mode=="enum":
                            labels=("IDLE","SLAVE","MASTER","RESET")
                            text=labels[int(value)] if float(value)==int(value) and 0<=int(value)<len(labels) else str(value)
                        else: text=str(value)
                    except (ValueError,TypeError,OverflowError): text=str(value)
                w.setText(text)
                if mode=="error":
                    w.setStyleSheet("color: #c43c3c;" if value not in (None,0) else "")
        if self.graphic is not None:
            if self.kind=="asyn_profile":
                self.graphic.set_values({k.split(":MCU-",1)[-1]:v for k,v in self._values.items()})
            else:
                self.graphic.set_values({k.rsplit("-",1)[-1]:v for k,v in self._values.items()})
        self.status.setText(f"{'DEMO · ' if self.demo else ''}{count}/{len(self.rows)} connected")
        if self._optional and not count:
            self.status.setText("Profiling PVs not connected (disabled, unsupported or IOC offline)")
        if hasattr(self,"trend_button"):
            self.trend_button.setEnabled(any(mode in ("ns","us") and self._values.get(pv) is not None for _,pv,mode in self.rows))
        self._controls()

    def _write(self,pv,value,mode,expected=None):
        if not self._can_write(pv):
            return
        if pv not in self._widgets or self._widgets[pv][1] not in ("switch","enum"):
            return
        generation=self._generation
        if generation!=self._generation or not self._can_write(pv):
            return
        if self.demo:
            self._overrides[pv]=value
            self._tick()
            return
        task=WriteTask(pv,value,self.timeout,mode,expected=expected)
        self._tasks.add(task)
        def done(error):
            self._tasks.discard(task)
            if not self._closed:
                self._controls()
                if error: QtWidgets.QMessageBox.warning(self,"Write not confirmed",error)
        task.signals.finished.connect(done)
        self._controls()
        QtCore.QThreadPool.globalInstance().start(task)

    def _choose_enum(self,pv):
        if self._widgets[pv][1]!="enum" or not self.isVisible() or not self.arm.isChecked() or self._tasks or self._values.get(pv) is None:
            return False
        generation=self._generation
        def select(choices,error):
            if generation!=self._generation or not self.isVisible() or not self.arm.isChecked() or self._closed:
                return
            if error or not choices:
                QtWidgets.QMessageBox.warning(self,"Enum unavailable",error or "No choices")
                return
            choice,ok=QtWidgets.QInputDialog.getItem(self,"Select state",pv,choices,0,False)
            if ok and generation==self._generation:
                self._write(pv,choices.index(choice),"caMenu")
        if self.demo:
            select(["IDLE","SLAVE","MASTER","RESET"],"")
        else:
            task=EnumTask(pv,self.timeout)
            self._tasks.add(task)
            def done(choices,error):
                self._tasks.discard(task)
                self._controls()
                select(choices,error)
            task.signals.finished.connect(done)
            self._controls()
            QtCore.QThreadPool.globalInstance().start(task)
        return True

    def _menu(self,pv,w,pos):
        menu=QtWidgets.QMenu(self)
        copy=menu.addAction("Copy PV name")
        copy.triggered.connect(lambda: QtWidgets.QApplication.clipboard().setText(pv))
        if self.on_plot and self._widgets[pv][1]!="text" and self._values.get(pv) is not None:
            trend=menu.addAction("Trend")
            trend.triggered.connect(lambda: self.on_plot([pv],demo_value=self._demo_value if self.demo else None))
            add=menu.addAction("Add to existing trend…")
            add.triggered.connect(lambda: self.on_plot([pv],add=True,demo_value=self._demo_value if self.demo else None))
        if hasattr(menu,"exec"): menu.exec(w.mapToGlobal(pos))
        else: menu.exec_(w.mapToGlobal(pos))

    def showEvent(self,event):
        super().showEvent(event)
        QtCore.QTimer.singleShot(0,self._start)

    def hideEvent(self,event):
        self._generation+=1
        self.arm.setChecked(False)
        self._stop()
        super().hideEvent(event)

    def closeEvent(self,event):
        self._closed=True
        self._stop()
        super().closeEvent(event)
