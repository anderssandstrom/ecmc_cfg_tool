"""Offline excitation preview for the Motion Analysis workspace."""
from qt_compat import QtCore, QtWidgets
from threading import Event
import math
import json
from pathlib import Path
import time
from ecmc_epics import EpicsClient
from ecmc_pv_subscriptions import shared_subscriptions
from autotune.live import run_waveform
from autotune.central import pv_prefix, select_axis, assert_reference_step
from autotune.sweep import sweep_plan, run_sweep
from ecmc_command_client import CommandClient
from datetime import datetime, timezone


def controller_snapshot(client, prefix, axis, stop=None):
    catalog=json.loads((Path(__file__).resolve().parent.parent/'ecmc_commands_cntrl.json').read_text())
    names={c['name'] for c in catalog['commands'] if c['name'].startswith('GetAxisCntrl')}
    setters={c['name'].split('.')[-1] for c in catalog['commands']}
    names={n for n in names if 'Set'+n[3:] in setters}
    names.update(('GetAxisCntrlNotchFrequency','GetAxisCntrlNotchQ','GetAxisCntrlNotchEnable','GetAxisDrvMode'))
    values, unavailable={}, []
    command=CommandClient.for_ioc(client,prefix)
    for name in sorted(names):
        if stop is not None and stop.is_set():
            unavailable.extend(sorted(names-set(values)-set(unavailable)))
            break
        try:
            value=float(command.query(f'{name}({int(axis)})'))
            if not math.isfinite(value): raise ValueError('Nonfinite readback')
            values[name]=value
        except Exception:
            unavailable.append(name)
    return dict(values=values,unavailable=unavailable)


Signal = getattr(QtCore, "Signal", None) or QtCore.pyqtSignal
from ecmc_tuning_qt import Trend


REASONS = {0:"Valid",1:"Stopped by operator",2:"Position limit",3:"Invalid feedback",
    4:"Following error",5:"Stopping clearance",6:"Rejected or aborted",10:"Invalid protection settings",
    11:"Position outside bounds",12:"Motion limits exceeded",13:"Drive unavailable",
    14:"Axis busy, blocked or not ready",15:"Encoder feedback not ready",16:"Unsupported drive mode",
    17:"Not at target",18:"Following error too large",19:"Active interlock",
    20:"Unsupported trajectory",21:"Insufficient stopping clearance",22:"Axis not homed",
    23:"Both software limits must be enabled",24:"Waveform rejected (check ramps, limits and cycle count)",
    25:"Step measured velocity or controller output exceeds MaxVel",26:"Step measured acceleration exceeds MaxAcc"}

class ValidationWorker(QtCore.QThread):
    result = Signal(str)
    def __init__(self, prefix, axis, settings, parent):
        super().__init__(parent)
        self.prefix, self.axis, self.settings = prefix, axis, settings
    def run(self):
        try:
            client=EpicsClient()
            pv=lambda suffix:pv_prefix(self.prefix)+suffix
            select_axis(client, self.prefix, self.axis)
            if client.optional_write_access(pv("Validate")) is not True:
                raise RuntimeError("IOC validation command unavailable")
            for key,value in self.settings.items():
                if client.optional_write_access(pv(key)) is not True:
                    raise RuntimeError("Not writable: "+pv(key))
                client.put(pv(key),value,wait=True)
            if self.settings.get("Mode")==3:
                assert_reference_step(client,self.prefix)
            client.put(pv("Validate"),self.axis,wait=True)
            client.put(pv("AbortReason")+".PROC",1,wait=True)
            reason=int(client.get(pv("AbortReason"),as_string=False,use_monitor=False))
            message=REASONS.get(reason,f"Reason {reason}")
            # Diagnostics are optional on older IOCs. Process the input
            # records after preflight to avoid displaying previous results.
            diagnostics={}
            for key in ("BoundVel","BoundAcc","StopDec","StopJerk","StopMargin",
                        "EffectiveLo","EffectiveHi","Origin"):
                try:
                    if client.optional_write_access(pv(key)+".PROC") is not True:
                        break
                    client.put(pv(key)+".PROC",1,wait=True)
                    value=float(client.get(pv(key),as_string=False,use_monitor=False))
                    if not math.isfinite(value):
                        break
                    diagnostics[key]=value
                except Exception:
                    break
            if len(diagnostics)==8:
                from autotune.excitation_suggestion import clearance_summary
                message+="\n"+clearance_summary(diagnostics,self.settings["Amp"])
            else:
                message+=" — numerical clearance diagnostics unavailable"
            self.result.emit(message)
        except Exception as ex:
            self.result.emit("Validation failed: "+str(ex))

class SamplerRecoveryWorker(QtCore.QThread):
    result = Signal(str)
    def __init__(self,prefix,session,parent):
        super().__init__(parent)
        self.prefix,self.session=prefix,session
    def run(self):
        from ecmc_fast_sampler import FastSampler
        try:
            FastSampler(EpicsClient(),self.prefix).recover(self.session)
            self.result.emit("Sampler recovered to idle. No motion requested. You can start a new acquisition.")
        except Exception as ex:
            self.result.emit("Sampler recovery failed: "+str(ex))

class ExcitationWorker(QtCore.QThread):
    progress = Signal(str)
    live = Signal(object, object)
    result = Signal(object)
    failure = Signal(str)
    diagnostic = Signal(object)
    session_started = Signal(object)
    session_finished = Signal(object)

    def __init__(self, prefix, axis, base, settings, parent, sweep=None):
        super().__init__(parent)
        self.args = prefix, axis, base, settings
        self.sweep = sweep
        self.stop = Event()
        self.parameters = {}

    def run(self):
        before={}
        status='failed'
        prefix,axis,base,settings=self.args
        try:
            client=EpicsClient()
            self.progress.emit('Reading controller snapshot…')
            before=controller_snapshot(client,prefix,axis,self.stop)
            self.session_started.emit(dict(prefix=prefix,axis=axis,base=base,started=datetime.now(timezone.utc).isoformat(),controller_before=before,excitation=self.parameters,settings=settings,plan=self.sweep[0] if self.sweep else None))
            if self.stop.is_set():
                status='stopped'
                return
            if self.sweep is None:
                self.result.emit(run_waveform(client, *self.args, self.stop, self.live.emit, self.progress.emit))
            else:
                prefix,axis,base,_=self.args
                plan,gap=self.sweep
                run_sweep(client,prefix,axis,base,plan,gap,self.stop,
                          self.live.emit,self.result.emit,self.progress.emit,self.diagnostic.emit)
                if self.stop.is_set(): self.result.emit(None)
            status='stopped' if self.stop.is_set() else 'complete'
        except Exception as ex:
            self.failure.emit(str(ex))
        finally:
            after={}
            if status=='complete':
                try: after=controller_snapshot(client,prefix,axis,self.stop)
                except Exception: pass
            comparable=bool(before.get('values')) and before.get('values')==after.get('values') and not before.get('unavailable') and not after.get('unavailable')
            self.session_finished.emit(dict(status=status,finished=datetime.now(timezone.utc).isoformat(),controller_after=after,controller_unchanged=comparable))


class ExcitationPreview(QtWidgets.QWidget):
    axis_sample = Signal(str, object)
    analysis_result = Signal(object)
    session_started = Signal(object)
    session_finished = Signal(object)
    def __init__(self,parent=None, prefix="", axis=1, base="", writes_allowed=None, read_config=None, read_lag=None):
        super().__init__(parent)
        self.read_config, self.read_lag = read_config, read_lag
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(5, 5, 5, 5)
        layout.setSpacing(3)
        self.prefix, self.axis, self.base = prefix, axis, base
        self.writes_allowed = writes_allowed or (lambda: False)
        self.worker = None
        self.validator = None
        self.recovery = None
        self.readbacks = {}
        self.leases = []
        self.notice=QtWidgets.QLabel('Motion test · experimental')
        self.notice.setWordWrap(True)
        self.notice.setStyleSheet('font-weight: bold;')
        layout.addWidget(self.notice)
        self.mode=QtWidgets.QComboBox()
        for label,key in (("Step response","step"),("Smooth move response","smooth"),("Single sine","sine"),
                          ("Stepped sine","stepped"),("Chirp","chirp")):
            self.mode.addItem(label,key)
        row=QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(QtWidgets.QLabel("Test"))
        row.addWidget(self.mode)
        self.advanced=QtWidgets.QCheckBox('More settings')
        self.advanced.setToolTip('Show timing and sampling parameters. Motion protection is always visible and active.')
        row.addWidget(self.advanced)
        row.addStretch()
        layout.addLayout(row)
        grid=QtWidgets.QGridLayout()
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(1)
        self.fields={}
        self.labels={}
        for i,(key,label,default) in enumerate((
                ("fs","Sample rate [Hz]","1000"),("amplitude","Amplitude [EGU]","0.05"),
                ("duration","Duration [s]","10"),("frequency","Start frequency [Hz]","1"),
                ("end","End frequency [Hz]","40"),("count","Frequency count","10"),
                ("settle","Ramp cycles","1"),("measure","Measurement periods","10"),
                ("gap","Gap [s]","1"))):
            field=QtWidgets.QLineEdit(default)
            caption=QtWidgets.QLabel(label)
            grid.addWidget(caption,i//4*2,i%4)
            grid.addWidget(field,i//4*2+1,i%4)
            self.fields[key]=field
            self.labels[key]=caption
        self.fields["measure"].setToolTip("Minimum number of full-amplitude periods per frequency, excluding both ramps. An extra period is included for capture margin.")
        self.parameter_grid=grid
        layout.addLayout(grid)
        self.plot=Trend([("command","Relative command","#287bc0")])
        self.plot.setMinimumHeight(145)
        self.plot_tabs=QtWidgets.QTabWidget()
        self.plot_tabs.addTab(self.plot,"Command preview")
        layout.addWidget(self.plot_tabs,1)
        amplitude_note=self.amplitude_note=QtWidgets.QLabel('Requested amplitude is a maximum. Stepped sine reduces amplitude as needed to respect velocity and acceleration limits, including ramps. See Sweep diagnostics for the effective amplitude at each frequency.')
        amplitude_note.setWordWrap(True)
        layout.addWidget(amplitude_note)
        self.info=QtWidgets.QLabel("Offline preview only. No motion commands are sent.")
        self.info.setWordWrap(True)
        self.tools_button=QtWidgets.QPushButton("Setup / recovery…")
        self.tools_menu=QtWidgets.QMenu(self.tools_button)
        for label,callback in (("Refresh preview",self.preview),("Save setup…",self.save_parameters),
                               ("Load setup…",self.load_parameters),("Project preset",self.load_default_parameters)):
            self.tools_menu.addAction(label).triggered.connect(callback)
        self.tools_menu.addSeparator()
        self.recover_action=self.tools_menu.addAction("Recover sampler…")
        self.recover_action.triggered.connect(self.recover_sampler)
        self.tools_button.setMenu(self.tools_menu)
        row.addWidget(self.tools_button)
        layout.addWidget(QtWidgets.QLabel("Motion limits"))
        limits=QtWidgets.QGridLayout()
        limits.setHorizontalSpacing(6)
        limits.setVerticalSpacing(1)
        self.limits={}
        self.limit_labels={}
        for i,(key,label) in enumerate((("MinPos","Min position"),("MaxPos","Max position"),("MaxVel","Max velocity"),("MaxAcc","Max acceleration"),("MaxLag","Max following error"),("RampTime","Ramp [s], 0 = auto"))):
            edit=QtWidgets.QLineEdit("0" if key=="RampTime" else "")
            self.limits[key]=edit
            self.limit_labels[key]=QtWidgets.QLabel(label)
            limits.addWidget(self.limit_labels[key],i//3*2,i%3)
            limits.addWidget(edit,i//3*2+1,i%3)
        layout.addLayout(limits)
        self.validation=QtWidgets.QLabel("Edit settings to review waveform limits.")
        self.validation.setWordWrap(True)
        layout.addWidget(self.validation)
        self.validate_button=QtWidgets.QPushButton("Check limits (no motion)")
        self.validate_button.clicked.connect(self.validate_on_ioc)
        actions=QtWidgets.QHBoxLayout()
        actions.setSpacing(4)
        actions.addWidget(self.validate_button)
        defaults=QtWidgets.QPushButton("Read axis limits")
        defaults.clicked.connect(self.initialize_limits)
        actions.addWidget(defaults)
        self.suggest = QtWidgets.QPushButton("Suggest sine setup")
        self.suggest.setToolTip("Use current axis limits to populate a conservative single sine; no IOC writes or motion")
        self.suggest.clicked.connect(self.suggest_parameters)
        actions.addWidget(self.suggest)
        self.suggest_amp=QtWidgets.QPushButton("Suggest amplitude")
        self.suggest_amp.setToolTip("Keep selected frequency, ramp, duration and limits; calculate amplitude only")
        self.suggest_amp.clicked.connect(self.suggest_amplitude)
        actions.addWidget(self.suggest_amp)
        layout.addLayout(actions)
        self.live_plot=Trend([("set","Set position","#287bc0"),("act","Actual position","#d06d22")])
        live_note=self.live_note=QtWidgets.QLabel('Live plot shows absolute position with automatic scaling. Excitation amplitude is half the setpoint peak-to-peak excursion, not the absolute position.')
        live_note.setWordWrap(True)
        layout.addWidget(live_note)
        self.plot_tabs.addTab(self.live_plot,"Measured motion")
        self.start=QtWidgets.QPushButton("Start single sine")
        self.stop=QtWidgets.QPushButton("STOP")
        self.kill=QtWidgets.QPushButton("Disable drive")
        self.kill.setToolTip("Disable drive and request stop; not a safety-rated emergency stop")
        self.kill.setEnabled(False)
        self.kill.clicked.connect(self.kill_live)
        self.stop.setEnabled(False)
        buttons=QtWidgets.QHBoxLayout()
        buttons.setSpacing(4)
        self.enable = QtWidgets.QPushButton("Enable drive")
        self.enable.setEnabled(False)
        self.enable.clicked.connect(self.enable_drive)
        buttons.addWidget(self.enable)
        buttons.addWidget(self.start)
        buttons.addWidget(self.stop)
        buttons.addWidget(self.kill)
        self.recover_button=QtWidgets.QPushButton("Recover sampler…")
        self.recover_button.setToolTip("Explicitly stop/reset a sampler left running after a GUI crash. No axis motion commands.")
        self.recover_button.clicked.connect(self.recover_sampler)
        self.recover_button.hide()
        self.axis_status=QtWidgets.QLabel("Axis status unavailable")
        self.axis_status.setWordWrap(True)
        layout.addWidget(self.axis_status)
        layout.addLayout(buttons)
        layout.addWidget(self.info)
        self.diag_toggle=QtWidgets.QToolButton()
        self.diag_toggle.setText("Run details")
        self.diag_toggle.setCheckable(True)
        self.diag_toggle.setChecked(False)
        layout.addWidget(self.diag_toggle)
        self.diag_panel=QtWidgets.QWidget()
        diag_layout=QtWidgets.QVBoxLayout(self.diag_panel)
        diag_layout.setContentsMargins(0,0,0,0)
        diag_layout.setSpacing(2)
        self.diag_progress=QtWidgets.QProgressBar()
        self.diag_progress.setFormat("%v / %m points")
        diag_layout.addWidget(self.diag_progress)
        self.diag_table=QtWidgets.QTableWidget(0,7)
        self.diag_table.setHorizontalHeaderLabels(["Hz","Amplitude","Status","Sample Hz","Missing blocks","Dropped","Detail"])
        self.diag_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.diag_table.verticalHeader().hide()
        self.diag_table.horizontalHeader().setStretchLastSection(True)
        self.diag_table.setMaximumHeight(145)
        diag_layout.addWidget(self.diag_table)
        self.diag_log=QtWidgets.QPlainTextEdit()
        self.diag_log.setReadOnly(True)
        self.diag_log.setMaximumBlockCount(1000)
        self.diag_log.setMaximumHeight(85)
        diag_layout.addWidget(self.diag_log)
        layout.addWidget(self.diag_panel)
        self.diag_panel.hide()
        self.diag_toggle.toggled.connect(self.diag_panel.setVisible)
        self._diag_rows=[]
        self.axis_sample.connect(self.receive_axis_status)
        self.destroyed.connect(lambda *_: self.release_status())
        self.start.clicked.connect(self.start_live)
        self.stop.clicked.connect(self.stop_live)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.advanced.toggled.connect(self._mode_changed)
        self.mode.setCurrentIndex(self.mode.findData("sine"))
        self._mode_changed()
        for field in (*self.fields.values(),*self.limits.values()):
            field.editingFinished.connect(self.settings_changed)
        if self.prefix and self.base:
            QtCore.QTimer.singleShot(0,self.initialize_limits)

    def project_parameter_path(self):
        widget=self
        while widget is not None:
            directory=getattr(widget,"_excitation_cfg_dir",None)
            if directory:
                return Path(directory)/f"excitation_M{int(self.axis)}.json"
            widget=widget.parent()
        return None

    def parameter_document(self):
        return dict(version=2, mode=self.mode.currentData(),
                    fields={k:float(v.text()) for k,v in self.fields.items()},
                    limits={k:float(v.text()) for k,v in self.limits.items()})

    def apply_parameter_document(self, data):
        if self.worker is not None or self.validator is not None:
            raise ValueError("Cannot load parameters during excitation or validation")
        data=dict(data)
        if data.get("version")==1 and data.get("mode")=="step":
            data["mode"]="smooth"  # Old presets must not become abrupt commands.
        if data.get("version") not in (1,2) or self.mode.findData(data.get("mode"))<0:
            raise ValueError("Unsupported excitation parameter file")
        values=[]
        for name, widgets in (("fields",self.fields),("limits",self.limits)):
            section=data[name]
            if set(section)!=set(widgets):
                raise ValueError("Unexpected or missing "+name)
            for key, widget in widgets.items():
                value=float(section[key])
                if not math.isfinite(value):
                    raise ValueError("Nonfinite parameter: "+key)
                values.append((widget,value))
        for widget,value in values:
            widget.setText(format(value,".12g"))
        self.mode.setCurrentIndex(self.mode.findData(data["mode"]))
        self._mode_changed()
        self.settings_changed()
        self.info.setText("Parameters loaded locally; review axis limits before Start.")

    def save_parameters(self):
        if self.worker is not None or self.validator is not None: return
        try:
            data=self.parameter_document()
            path,_=QtWidgets.QFileDialog.getSaveFileName(self,"Save excitation parameters",str(self.project_parameter_path() or "excitation.json"),"JSON (*.json)")
            if path:
                Path(path).write_text(json.dumps(data,indent=2,allow_nan=False)+"\n",encoding="utf-8")
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self,"Save parameters",str(ex))

    def load_parameters(self):
        if self.worker is not None or self.validator is not None: return
        path,_=QtWidgets.QFileDialog.getOpenFileName(self,"Load excitation parameters",str(self.project_parameter_path() or ""),"JSON (*.json)")
        if path: self._load_parameter_path(Path(path))

    def load_default_parameters(self):
        if self.worker is not None or self.validator is not None: return
        path=self.project_parameter_path()
        if path is None:
            self.load_parameters()
        else:
            self._load_parameter_path(path)

    def _load_parameter_path(self,path):
        try:
            self.apply_parameter_document(json.loads(path.read_text(encoding="utf-8")))
        except Exception as ex:
            QtWidgets.QMessageBox.warning(self,"Load parameters",str(ex))

    def settings(self):
        settings={k:float(v.text()) for k,v in self.limits.items()}
        for name,key in (("Amp","amplitude"),("Freq","frequency"),("Duration","duration")):
            settings[name]=float(self.fields[key].text())
        if not all(math.isfinite(v) for v in settings.values()):
            raise ValueError("Finite settings required")
        settings["Mode"]={"sine":0,"stepped":0,"smooth":1,"chirp":2,"step":3}[self.mode.currentData()]
        settings["EndFreq"]=float(self.fields["end"].text()) if settings["Mode"]==2 else settings["Freq"]
        if settings["Mode"] in (1,2):
            from autotune.excitation import broadband_ramp
            settings["RampTime"]=broadband_ramp(settings["Duration"],settings["RampTime"])
        return settings

    def settings_changed(self):
        self.validation.setToolTip("")
        if self.mode.currentData() not in ("sine","stepped","step","smooth","chirp"): return
        self.preview()
        if self.mode.currentData()=="stepped":
            self.validation.setText("Each sweep point is individually validated on IOC before motion.")
            return
        try:
            v=self.settings()
            if v["Mode"]==3:
                if v["Amp"]>v["MaxLag"]: raise ValueError("Step amplitude exceeds following-error allowance")
                self.validation.setText("Step, hold, then return. Check limits before starting.")
                self.validation.setToolTip("One-cycle reference step with no velocity feed-forward. MaxVel checks measured velocity and controller output; MaxAcc checks measured acceleration. Baseline 25%, hold 50%, return observation 25%.")
                return
            if v["Mode"]:
                from autotune.excitation import broadband_bounds
                vel,acc=broadband_bounds(v["Mode"],v["Amp"],v["Duration"],v["Freq"],v["EndFreq"],v["RampTime"])
                msg=f"Ramp {v['RampTime']:.4g} s. Required / allowed: velocity {vel:.4g} / {v['MaxVel']:.4g} EGU/s | acceleration {acc:.4g} / {v['MaxAcc']:.4g} EGU/s²"
                if vel>v["MaxVel"] or acc>v["MaxAcc"]: msg+=" — exceeds entered limits; reduce amplitude or chirp end frequency"
                self.validation.setText(msg+". Validate on IOC for full checks.")
                return
            if v["Freq"]<=0 or v["Amp"]<=0 or v["RampTime"]<0:
                raise ValueError("Positive amplitude and frequency required")
            from autotune.excitation_suggestion import waveform_bounds
            vel,acc=waveform_bounds(v["Freq"],v["Amp"],v["RampTime"])
            msg=f"Required / allowed: velocity {vel:.4g} / {v['MaxVel']:.4g} EGU/s | acceleration {acc:.4g} / {v['MaxAcc']:.4g} EGU/s²"
            if vel>v["MaxVel"] or acc>v["MaxAcc"]: msg+=" — exceeds entered limits"
            self.validation.setText(msg+"; validate on IOC for full checks.")
        except Exception as ex:
            self.validation.setText("Settings incomplete: "+str(ex))

    def validate_on_ioc(self):
        if self.worker is not None or self.validator is not None or self.recovery is not None or not self.writes_allowed(): return
        try: settings=self.settings()
        except ValueError as ex:
            self.validation.setText(str(ex)); return
        self.validator=ValidationWorker(self.prefix,self.axis,settings,self)
        self.validator.result.connect(self.validation.setText)
        self.validator.finished.connect(self.validation_finished)
        self.validate_button.setEnabled(False)
        self.suggest.setEnabled(False)
        self.suggest_amp.setEnabled(False)
        self.start.setEnabled(False)
        self.enable.setEnabled(False)
        self.mode.setEnabled(False)
        for field in (*self.fields.values(),*self.limits.values()): field.setEnabled(False)
        self.validation.setText("Validating on IOC — no motion requested…")
        self.validator.start()

    def validation_finished(self):
        worker=self.validator
        self.validator=None
        worker.deleteLater()
        self.mode.setEnabled(True)
        for field in (*self.fields.values(),*self.limits.values()): field.setEnabled(True)
        self.update_axis_status()

    def showEvent(self,event):
        super().showEvent(event)
        if self.base and not self.leases:
            for key in ("EnaAct","EnaCmd-RB","ErrId","Stat","Excite-State","Excite-AbortReason","Excite-Axis"):
                def cb(value=None,severity=None,_key=key,**kwargs):
                    self.axis_sample.emit(_key,None if severity==3 else value)
                try:
                    self.leases.append(shared_subscriptions.acquire((pv_prefix(self.prefix)+key[7:] if key.startswith("Excite-") else self.base+"-"+key),callback=cb,
                        connection_callback=lambda conn=False,_key=key,**kw: self.axis_sample.emit(_key,None) if not conn else None))
                except Exception:
                    pass

    def hideEvent(self,event):
        self.release_status()
        super().hideEvent(event)

    def release_status(self):
        for lease in self.leases:
            lease.close()
        self.leases.clear()
        self.readbacks.clear()

    def receive_axis_status(self,key,value):
        try:
            value=float(value)
            self.readbacks[key]=int(value) if math.isfinite(value) else None
        except (TypeError,ValueError,OverflowError):
            self.readbacks[key]=None
        self.update_axis_status()

    def update_axis_status(self):
        d=self.readbacks
        stat=d.get("Stat")
        def bit(n):
            return None if stat is None else (stat>>n)&1
        def flag(value,yes,no):
            return yes if value==1 else no if value==0 else "unknown"
        err=d.get("ErrId")
        state=d.get("Excite-State")
        phase={0:"Idle",1:"Ramp up",2:"Measurement",3:"Ramp down",4:"Complete",5:"Stopping",6:"Aborted",7:"Preparing drive"}.get(state,"Unavailable")
        self.axis_status.setText(
            "Drive: "+flag(d.get("EnaAct"),"enabled","disabled")+
            "  |  Request: "+flag(d.get("EnaCmd-RB"),"ON","OFF")+
            "  |  Busy: "+flag(bit(3),"yes","no")+
            "  |  Error: "+("unknown" if err is None else f"0x{err:x}")+
            "  |  IOC axis: "+str(d.get("Excite-Axis", "unknown"))+
            "  |  Excitation: "+phase+
            "  |  Abort reason: "+REASONS.get(d.get("Excite-AbortReason"),str(d.get("Excite-AbortReason","unknown"))))
        self.validate_button.setEnabled(bool(self.base and self.prefix and self.worker is None and self.validator is None and self.writes_allowed() and self.mode.currentData() in ("sine","step","smooth","chirp") and state in (0,4,6)))
        self.suggest.setEnabled(bool(self.base and self.worker is None and self.validator is None))
        self.suggest_amp.setEnabled(bool(self.base and self.worker is None and self.validator is None and self.mode.currentData()=="sine"))
        self.enable.setEnabled(self.can_enable())
        self.start.setEnabled(bool(self.base and self.prefix and self.mode.currentData() in ("sine","stepped","step","smooth","chirp") and
                                   self.worker is None and self.validator is None and self.writes_allowed() and
                                   state in (0,4,6)))

        status_details=self.axis_status.text()
        self.axis_status.setToolTip(status_details)
        if not self.advanced.isChecked():
            brief="Drive "+flag(d.get("EnaAct"),"enabled","disabled")+" · "+phase
            if state==6: brief+=" — "+REASONS.get(d.get("Excite-AbortReason"),"See run details")
            if err: brief+=f" · Axis error 0x{err:x}"
            self.axis_status.setText(brief)
        self.recover_button.setEnabled(bool(self.prefix and self.worker is None and self.validator is None and self.recovery is None and self.writes_allowed()))
        self.recover_action.setEnabled(self.recover_button.isEnabled())
        if self.recovery is not None:
            for button in (self.start,self.enable,self.validate_button,self.suggest,self.suggest_amp): button.setEnabled(False)

    def recover_sampler(self):
        if self.worker is not None or self.validator is not None or self.recovery is not None or not self.writes_allowed(): return
        from ecmc_fast_sampler import FastSampler
        try:
            sampler=FastSampler(EpicsClient(),self.prefix)
            session=int(sampler.fresh("Session"))
            if QtWidgets.QMessageBox.question(self,"Recover IOC sampler",
                f"Stop/reset IOC sampler session {session}?\nThis interrupts any other client using that sampler.\nNo axis motion is requested; recovery is refused while excitation is active.",
                QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,QtWidgets.QMessageBox.No)!=QtWidgets.QMessageBox.Yes:
                return
            self.recovery=SamplerRecoveryWorker(self.prefix,session,self)
            self.recovery.result.connect(self.info.setText)
            self.recovery.finished.connect(self.recovery_finished)
            self.update_axis_status()
            self.info.setText("Recovering IOC sampler…")
            self.recovery.start()
        except Exception as ex:
            self.info.setText("Sampler recovery failed: "+str(ex))

    def recovery_finished(self):
        worker=self.recovery
        self.recovery=None
        worker.deleteLater()
        self.update_axis_status()

    def can_enable(self):
        d=self.readbacks
        stat=d.get("Stat")
        return bool(self.base and self.worker is None and self.recovery is None and self.writes_allowed() and
                    d.get("ErrId")==0 and d.get("EnaAct")==0 and
                    d.get("EnaCmd-RB")==0 and stat is not None and
                    not stat & ((1<<3)|(1<<5)|(1<<23)) and stat & (1<<10))

    def enable_drive(self):
        if not self.can_enable():
            return
        if QtWidgets.QMessageBox.question(self,"Enable drive",f"Enable {self.base}?",
                QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No)!=QtWidgets.QMessageBox.Yes:
            return
        if not self.can_enable():
            self.info.setText("Enable cancelled — axis status changed")
            return
        try:
            EpicsClient().put(self.base+"-EnaCmd",1,wait=True)
            self.info.setText("Enable requested — waiting for drive readback")
        except Exception as ex:
            self.info.setText("Enable failed: "+str(ex))

    def initialize_limits(self, overwrite=False):
        if self.worker is not None or self.validator is not None or not self.base:
            return
        try:
            client=EpicsClient()
        except Exception as ex:
            self.info.setText("Cannot initialize limits: "+str(ex))
            return
        def read(suffix):
            try:
                value=float(client.get(self.base+"-"+suffix,as_string=False,use_monitor=False))
                return value if math.isfinite(value) else None
            except Exception:
                return None
        pos,tweak,vel,acc=(read(s) for s in ("PosAct","TwkDstCmd","TgtVelCmd","AccCmd"))
        if not tweak:
            try:
                tweak=float(client.get(self.base+".TWV",as_string=False,use_monitor=False))
            except Exception:
                tweak=None
        values={}
        try:
            config=self.read_config() if self.read_config else {}
        except Exception:
            config={}
        if pos is not None and tweak is not None and math.isfinite(tweak) and abs(tweak)>0:
            lo,hi=pos-abs(tweak),pos+abs(tweak)
            if config.get("lo_enabled")==1 and config.get("lo") is not None:
                lo=max(lo,float(config["lo"]))
            if config.get("hi_enabled")==1 and config.get("hi") is not None:
                hi=min(hi,float(config["hi"]))
            if lo<pos<hi: values.update(MinPos=lo,MaxPos=hi)
        if vel is not None and vel>0:
            if config.get("vmax_enabled")==1 and config.get("vmax") is not None:
                vel=min(vel,float(config["vmax"]))
            if vel>0: values["MaxVel"]=vel
        if acc is not None and acc>0: values["MaxAcc"]=acc
        try:
            lag=float(self.read_lag()) if self.read_lag else None
            if lag is not None and math.isfinite(lag) and lag>0: values["MaxLag"]=lag
        except Exception:
            pass
        for key,value in values.items():
            if overwrite or not self.limits[key].text().strip(): self.limits[key].setText(format(value,".10g"))
        missing=[key for key,field in self.limits.items() if not field.text().strip()]
        self.info.setText("Initialized from axis; review limits before Start." if not missing else "Enter missing limits: "+", ".join(missing))

    def suggest_amplitude(self):
        if self.worker is not None or self.validator is not None or not self.base:
            return
        try:
            from autotune.excitation_suggestion import suggest_sine
            v=self.settings()
            pos=float(EpicsClient().get(self.base+"-PosAct",as_string=False,use_monitor=False))
            config=self.read_config() if self.read_config else {}
            if config.get("lo_enabled")!=1 or config.get("hi_enabled")!=1:
                raise ValueError("Both native software limits must be enabled")
            room=min(pos-max(v["MinPos"],config["lo"]),min(v["MaxPos"],config["hi"])-pos)-v["MaxLag"]
            if v["MaxLag"]<=0:
                raise ValueError("Positive following-error allowance required")
            result=suggest_sine(room,v["MaxVel"],v["MaxAcc"],v["Freq"],v["RampTime"],v["Duration"])
            self.fields["amplitude"].setText(format(result["amplitude"],".10g"))
            self.settings_changed()
            self.info.setText("Amplitude suggested for selected frequency. Validate on IOC before Start.")
        except Exception as ex:
            self.info.setText("Cannot suggest amplitude: "+str(ex))

    def suggest_parameters(self):
        if self.worker is not None or self.validator is not None or not self.base:
            return
        # Preserve explicitly entered limits when optional axis readbacks
        # are unavailable; never invent missing protection values.
        previous={key:field.text() for key,field in self.limits.items()}
        try:
            self.limits["RampTime"].setText("0")
            self.initialize_limits(overwrite=True)
            for key,field in self.limits.items():
                if not field.text().strip():
                    raise ValueError("Missing "+key+"; enter this limit manually")
            limits={key:float(field.text()) for key,field in self.limits.items()}
            pos=float(EpicsClient().get(self.base+"-PosAct",as_string=False,use_monitor=False))
            config=self.read_config() if self.read_config else {}
            if config.get("lo_enabled")!=1 or config.get("hi_enabled")!=1:
                raise ValueError("Both native software limits must be enabled")
            room=min(pos-limits["MinPos"],limits["MaxPos"]-pos)
            if not all(math.isfinite(v) for v in (*limits.values(),pos,room)) or min(room,limits["MaxVel"],limits["MaxAcc"],limits["MaxLag"])<=0:
                raise ValueError("Valid axis limits and position required")
            # Keep the configured following-error allowance; reserve room for it.
            room-=limits["MaxLag"]
            if room<=0:
                raise ValueError("Position window is smaller than following-error allowance")
            from autotune.excitation_suggestion import suggest_sine
            values=suggest_sine(room,limits["MaxVel"],limits["MaxAcc"])
            self.mode.setCurrentIndex(self.mode.findData("sine"))
            for key,value in values.items():
                self.fields[key].setText(format(value,".10g"))
            self.settings_changed()
            self.info.setText("Suggested from axis and entered limits. No motion or IOC writes. Validate on IOC before Start.")
        except Exception as ex:
            for key,value in previous.items(): self.limits[key].setText(value)
            self.info.setText("Cannot suggest parameters: "+str(ex))

    def _mode_changed(self,*_):
        mode=self.mode.currentData()
        self.start.setText("Start stepped sine" if mode=="stepped" else "Start "+{"sine":"single sine","step":"step response","smooth":"smooth move response","chirp":"chirp"}.get(mode,mode))
        self.update_axis_status()
        self.labels["frequency"].setText("Frequency [Hz]" if mode=="sine" else "Start frequency [Hz]")
        self.labels["fs"].setText("Preview sample rate [Hz]" if mode=="sine" else "Sample rate [Hz]")
        shown={"fs","amplitude"}
        if mode!="stepped": shown.add("duration")
        if mode not in ("step","smooth"): shown.add("frequency")
        if mode in ("stepped","chirp"): shown.add("end")
        if mode=="stepped": shown.update(("count","settle","measure","gap"))
        if not self.advanced.isChecked(): shown.discard('fs')
        if mode=='stepped' and not self.advanced.isChecked():
            shown.intersection_update(('amplitude','frequency','end','count'))
        for i,key in enumerate(k for k in self.fields if k in shown):
            self.parameter_grid.addWidget(self.labels[key],i//4*2,i%4)
            self.parameter_grid.addWidget(self.fields[key],i//4*2+1,i%4)
        for key,field in self.fields.items():
            field.setVisible(key in shown)
            self.labels[key].setVisible(key in shown)
        if mode=='stepped':
            self.advanced.setToolTip('Timing: '+', '.join(self.labels[k].text()+' = '+self.fields[k].text() for k in ('fs','settle','measure','gap'))+'; motion limits always visible.')

        self.live_note.setText("Live plot shows absolute position. Amplitude is the position change from baseline to plateau." if mode in ("step","smooth") else "Live plot shows absolute position. Amplitude is half the setpoint peak-to-peak excursion.")
        self.limits["RampTime"].setEnabled(mode!="step")
        self.limits["RampTime"].setToolTip("Not used for a one-cycle reference step" if mode=="step" else "0 selects an automatic smooth ramp")
        self.amplitude_note.setVisible(mode=="stepped" and self.advanced.isChecked())
        self.live_note.setVisible(self.advanced.isChecked())
        self.suggest.setVisible(self.advanced.isChecked())
        self.suggest_amp.setVisible(self.advanced.isChecked() and mode=="sine")
        self.limits["RampTime"].setVisible(mode!="step")
        self.limit_labels["RampTime"].setVisible(mode!="step")
        self.settings_changed()

    def make_sweep_plan(self):
        val=lambda key:float(self.fields[key].text())
        return sweep_plan({k:float(v.text()) for k,v in self.limits.items()},
                          val("frequency"),val("end"),int(self.fields["count"].text()),
                          val("amplitude"),val("settle"),val("measure"),val("gap"),val("fs"))

    def preview(self):
        try:
            import numpy as np
            from autotune.excitation import stepped_sine,waveform
            def val(key): return float(self.fields[key].text())
            mode=self.mode.currentData()
            if mode=="stepped":
                plan=self.make_sweep_plan()
                fs=val("fs")
                gap=round(val("gap")*fs)
                total=sum(round(p["Duration"]*fs) for p in plan)+gap*(len(plan)-1)
                if total>2000000:
                    raise ValueError("Preview exceeds two million samples")
                chunks=[]
                for i,p in enumerate(plan):
                    tt=np.arange(round(p["Duration"]*fs))/fs
                    x=np.clip(np.minimum(tt,p["Duration"]-tt)/p["RampTime"],0,1)
                    chunks.append(p["Amp"]*np.sin(2*np.pi*p["Freq"]*tt)*x**3*(10+x*(-15+6*x)))
                    if gap and i+1<len(plan): chunks.append(np.zeros(gap))
                u=np.concatenate(chunks)
                t=np.arange(len(u))/fs
            else:
                frequency=val("frequency") if mode not in ("step","smooth") else 1.
                end=val("end") if mode=="chirp" else frequency
                t,u=waveform(mode,val("fs"),val("amplitude"),val("duration"),frequency,end, ramp_seconds=float(self.limits["RampTime"].text()) if mode in ("smooth","chirp") else None)
                if mode=="sine":
                    ramp=float(self.limits["RampTime"].text()) or 1/frequency
                    if not math.isfinite(ramp) or ramp<=0:
                        raise ValueError("Invalid ramp")
                    ramp=math.ceil(ramp*val("fs"))/val("fs")
                    duration=len(t)/val("fs")
                    if 2*ramp>=duration:
                        raise ValueError("Ramp leaves no measurement interval")
                    x=np.clip(np.minimum(t,duration-t)/ramp,0,1)
                    u=u*x**3*(10+x*(-15+6*x))
            self.plot.freeze(False)
            self.plot.clear()
            origin=time.monotonic()-float(t[-1])
            self.plot.history=max(.001,float(t[-1]))
            # Retain peaks within time buckets for display only; analysis data untouched.
            stride=max(1,int(np.ceil(len(t)/15000)))
            for start in range(0,len(t),stride):
                block=u[start:start+stride]
                for i in sorted(set((start+int(np.argmin(block)),start+int(np.argmax(block))))):
                    self.plot.append("command",origin+float(t[i]),float(u[i]))
            self.plot.freeze(True)
            self.plot.update()
            self.info.setText(f"Offline preview · {len(t)/val('fs'):.3g} s · {min(u):.5g} to {max(u):.5g} EGU. No motion sent.")
            self.info.setToolTip(f"{len(t)} preview samples at {val('fs'):g} Hz")
        except Exception as ex:
            self.plot.clear()
            self.plot.update()
            self.info.setText("Preview failed: "+str(ex))

    def start_live(self):
        if self.worker is not None or self.validator is not None or self.recovery is not None or self.mode.currentData() not in ("sine","stepped","step","smooth","chirp"):
            return
        if not self.writes_allowed():
            self.info.setText("Motion writes not permitted for this axis.")
            return
        sweep=None
        try:
            settings=self.settings()
            if not all(math.isfinite(v) for v in settings.values()):
                raise ValueError("Finite settings required")
            if self.mode.currentData()=="stepped":
                val=lambda key:float(self.fields[key].text())
                # Require the operator to enter the actual IOC cycle rate.
                plan=self.make_sweep_plan()
                sweep=(plan,val("gap"))
                msg=(f"Execute {len(plan)} sequential excitations on {self.base}?\n"
                     f"{plan[0]['Freq']:.5g}–{plan[-1]['Freq']:.5g} Hz; "
                     f"maximum amplitude {val('amplitude'):g} EGU.\n"
                     "Each point is validated; Stop cancels the sequence.")
                if QtWidgets.QMessageBox.question(self,"Start stepped sine",msg,
                    QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No)!=QtWidgets.QMessageBox.Yes:
                    return
        except (ValueError,OverflowError) as ex:
            self.info.setText("Invalid settings: "+str(ex)); return
        self.live_plot.freeze(False)
        self.live_plot.clear()
        self.diag_log.clear()
        self._diag_rows=[]
        self.diag_table.setRowCount(0)
        if sweep:
            self._diag_rows=[dict(frequency=p["Freq"],amplitude=p["Amp"],status="Pending") for p in plan]
            self.diag_progress.setRange(0,len(plan))
            self.diag_progress.setValue(0)
            for i in range(len(plan)): self.render_diagnostic(i)
            self.diag_toggle.setChecked(True)
        else:
            self.diag_progress.setRange(0,1)
            self.diag_progress.setValue(0)
        self.plot_tabs.setCurrentWidget(self.live_plot)
        self.live_plot.history=settings["Duration"]+1.0
        self.worker=ExcitationWorker(self.prefix,self.axis,self.base,settings,self,sweep=sweep)
        self.worker.parameters=self.parameter_document()
        self.worker.session_started.connect(self.session_started.emit)
        self.worker.session_finished.connect(self.session_finished.emit)
        self.suggest.setEnabled(False)
        self.suggest_amp.setEnabled(False)
        self.worker.progress.connect(self.log_progress)
        self.worker.diagnostic.connect(self.receive_diagnostic)
        self.worker.live.connect(self.live_update)
        self.worker.result.connect(self.live_result)
        self.worker.failure.connect(self.live_failure)
        self.worker.finished.connect(self.live_finished)
        self.start.setEnabled(False)
        self.validate_button.setEnabled(False)
        self.enable.setEnabled(False)
        self.stop.setEnabled(True)
        self.kill.setEnabled(True)
        self.mode.setEnabled(False)
        for field in (*self.fields.values(),*self.limits.values()): field.setEnabled(False)
        self.info.setText("Starting synchronized RT streaming…")
        self.worker.start()

    def stop_live(self):
        if self.worker:
            self.worker.stop.set()
            self.info.setText("Controlled stop requested…")

    def log_progress(self,message):
        self.info.setText(message)
        self.diag_log.appendPlainText(time.strftime("%H:%M:%S")+"  "+message)

    def live_failure(self,message):
        self.log_progress("Excitation failed: "+message)
        self.diag_toggle.setChecked(True)

    def receive_diagnostic(self,row):
        i=row["index"]
        if not 0<=i<len(self._diag_rows): return
        self._diag_rows[i].update(row)
        self.render_diagnostic(i)
        self.diag_progress.setValue(sum(r.get("status") in ("Complete","Low quality","Rejected") for r in self._diag_rows))
        if row.get("detail"): self.diag_log.appendPlainText(row["detail"])

    def render_diagnostic(self,i):
        r=self._diag_rows[i]
        self.diag_table.setRowCount(len(self._diag_rows))
        for j,key in enumerate(("frequency","amplitude","status","rate","missing","dropped","detail")):
            v=r.get(key,"")
            item=QtWidgets.QTableWidgetItem(f"{v:.6g}" if isinstance(v,(float,int)) else str(v))
            item.setToolTip(str(v))
            self.diag_table.setItem(i,j,item)

    def live_update(self,series,meta):
        origin=time.monotonic()
        states=series.get("mcu.exc.state",[])
        active=[stamp for stamp,value in states if value in (1,2,3,5)]
        if not active: return
        self.live_plot.freeze(False)
        self.live_plot.clear()
        first=active[0]-.25 if active else None
        last_active=active[-1]+.5 if active else None
        end=min(states[-1][0],last_active) if active else None
        if first is not None and end is not None:
            self.live_plot.history=max(.1,end-first)
        for key,suffix in (("set","traj.setpos"),("act","enc.actpos")):
            rows=series.get(f"ax{self.axis}.{suffix}",[])
            if not rows: continue
            if first is not None:
                rows=[row for row in rows if first<=row[0]<=end]
            if not rows: continue
            last=end if end is not None else rows[-1][0]
            stride=max(1,len(rows)//5000)
            for stamp,value in rows[::stride]:
                self.live_plot.append(key,origin+stamp-last,value)
        self.live_plot.freeze(True)
        self.live_plot.update()

    def live_result(self,result):
        if result is None:
            self.info.setText("Stopped — no tuning result")
        else:
            if result.get("mode") in ("step","chirp"):
                self.info.setText(result["summary"])
                self.analysis_result.emit(result)
                return
            self.info.setText(f"{result['frequency']:g} Hz: gain {result['gain']:.4g}, phase {result['phase_deg']:.2f}°, fit R² {min(result['r2_set'],result['r2_actual']):.3f}")
            self.analysis_result.emit(result)

    def live_finished(self):
        worker=self.worker
        self.worker=None
        worker.deleteLater()
        self.stop.setEnabled(False)
        self.kill.setEnabled(False)
        self.mode.setEnabled(True)
        for field in (*self.fields.values(),*self.limits.values()): field.setEnabled(True)
        # RT streaming may observe completion before the EPICS monitor.
        # Refresh authoritative readbacks rather than guessing completion.
        try:
            client=EpicsClient()
        except Exception:
            client=None
        for key in ("Excite-State","Excite-AbortReason","Excite-Axis","Stat","EnaAct","EnaCmd-RB","ErrId"):
            try:
                value=client.get((pv_prefix(self.prefix)+key[7:] if key.startswith("Excite-") else self.base+"-"+key),as_string=False,use_monitor=False)
                self.receive_axis_status(key,value)
            except Exception:
                self.receive_axis_status(key,None)
        self.live_plot.freeze(True)
        message=self.info.text()
        self._mode_changed()
        self.info.setText(message)

    def kill_live(self):
        self.stop_live()
        try:
            client=EpicsClient()
            errors=[]
            for suffix,value in (("EnaCmd",0),("StpCmd",1)):
                try: client.put(self.base+"-"+suffix,value,wait=False)
                except Exception as ex: errors.append(str(ex))
            self.info.setText("Drive disable requested — verify disabled readback" if not errors else
                              "KILL write failed — verify locally: "+"; ".join(errors))
        except Exception as ex:
            self.info.setText("KILL failed — verify locally: "+str(ex))

class ExcitationDialog(QtWidgets.QDialog):
    def __init__(self, prefix, axis, base, parent=None, writes_allowed=None):
        super().__init__(parent)
        self.setWindowTitle("Excitation — "+base)
        self.resize(1000,650)
        layout=QtWidgets.QVBoxLayout(self)
        self.panel=ExcitationPreview(self,prefix,axis,base,writes_allowed)
        layout.addWidget(self.panel)

    def reject(self):
        if any(getattr(self.panel,key,None) is not None for key in ("worker","validator","recovery")):
            self.panel.stop_live()
            return
        super().reject()

    def closeEvent(self,event):
        if any(getattr(self.panel,key,None) is not None for key in ("worker","validator","recovery")):
            self.panel.stop_live()
            event.ignore()
            return
        super().closeEvent(event)

if __name__=="__main__":
    import argparse
    import sys
    parser=argparse.ArgumentParser(description="Experimental ECMC single-sine commissioning")
    parser.add_argument("--prefix",required=True,help="IOC prefix")
    parser.add_argument("--axis",type=int,required=True,help="Native axis number")
    parser.add_argument("--base",required=True,help="Exact native axis PV base")
    parser.add_argument("--allow-motion",action="store_true",help="Explicitly enable experimental motion commands")
    args=parser.parse_args()
    app=QtWidgets.QApplication(sys.argv[:1])
    from core.ecmc_fault_log import enable_fault_log
    enable_fault_log()
    dialog=ExcitationDialog(args.prefix,args.axis,args.base,writes_allowed=lambda:args.allow_motion)
    dialog.show()
    sys.exit(app.exec_() if hasattr(app,"exec_") else app.exec())
