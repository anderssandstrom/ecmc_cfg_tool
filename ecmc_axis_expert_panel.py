"""Visibility-scoped axis commissioning controls."""
import math
import time
from collections import deque
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_axis_diagnostics import position_trend_pvs, axis_signals, NATIVE_EDIT, MOTOR_EDIT, NATIVE_ACTIONS, MOTOR_ACTIONS, BOOL_COMMANDS, BOOL_STATUS, MOTION_ENUMS, format_axis_value, axis_status_value, decode_msta, MSTA_BITS, axis_alarm_summary
from ecmc_hardware_widgets import SignalValue, BooleanValue, BooleanStatus, AlarmSummary
from ecmc_axis_write import AxisWriteTask
from ecmc_asyn_group import AsynGroupLabel
from ecmc_axis_position import PositionTask, HomeTask, VelocityTask, MotorStopTask, KillTask, EncoderModeTask, SourceModeTask
from ecmc_axis_overview import CompactAxisPositionBar, AxisStatusIcon, LivePositionTrend
from ecmc_compact_layout import BoundedTabWidget
from ecmc_encoder_homing_panel import EncoderHomingPanel
from ecmc_encoder_overview import EncoderOverview
from ecmc_demo_model import DemoMotion
from ecmc_source_mode import SOURCE_COMMANDS, source_label
from ecmc_homing_spec import HOME_PROCEDURES, home_procedure_label
from ecmc_homing_indicators import HomingIndicators
from ecmc_hardware_write import parse_write_value, EnumTask, WriteTask

class ControllerDiagram(QtWidgets.QWidget):
    """Compact conceptual position-feedback diagram; not a drive-mode model."""
    def __init__(self):
        super().__init__()
        self.setFixedHeight(104)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
        self.setMinimumWidth(250)
        self.setToolTip("Conceptual position feedback. Actual drive mode, feedforward, inner loops and limits are shown in the Controller App.")

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        scale=min(self.width()/360.0,self.height()/100.0,1.0)
        p.translate((self.width()-360*scale)/2,(self.height()-100*scale)/2)
        p.scale(scale,scale)
        fg=self.palette().color(QtGui.QPalette.Text)
        p.setPen(QtGui.QPen(fg,1.2))
        def line(x,y,a,b):
            p.drawLine(QtCore.QPointF(x,y),QtCore.QPointF(a,b))
        def arrow(x,y,a,b):
            line(x,y,a,b)
            angle=math.atan2(b-y,a-x)
            for offset in (-.5,.5):
                line(a,b,a-6*math.cos(angle+offset),b-6*math.sin(angle+offset))
        def label(x,y,w,h,text):
            p.drawText(QtCore.QRectF(x,y,w,h),QtCore.Qt.AlignCenter,text)
        label(1,7,55,16,"PosSet")
        arrow(4,36,63,36)
        p.drawEllipse(QtCore.QPointF(76,36),12,12)
        label(64,24,24,24,"Σ")
        label(53,20,12,12,"+")
        label(81,48,12,12,"−")
        arrow(88,36,121,36)
        label(87,7,40,16,"Error")
        p.drawRoundedRect(QtCore.QRectF(121,16,100,40),4,4)
        label(121,16,100,20,"Position PID")
        label(121,36,100,18,"P · I · D")
        arrow(221,36,258,36)
        p.drawRoundedRect(QtCore.QRectF(258,16,94,40),4,4)
        label(258,16,94,40,"Drive / axis")
        line(305,56,305,80)
        line(305,80,76,80)
        arrow(76,80,76,48)
        label(140,81,100,17,"PosAct feedback")
        p.end()


class AxisExpertPanel(QtWidgets.QWidget):
    def __init__(self, base, axis_id, demo=False, on_plot=None, actions=(), interface="native", ioc_prefix=None):
        super().__init__()
        self.base,self.demo,self.on_plot = base,demo,on_plot
        self._diagnosis_prefix=ioc_prefix
        self.diagnosis_context_loader=None
        self._diagnosis_popup=None
        self._axis_trend_action=next((fn for caption,fn in actions if caption in ("Trend & Tuning","Trend")),None)
        self._tuning_action=next((fn for caption,fn in actions if caption=="Tuning"),None)
        self._controller_action=next((fn for caption,fn in actions if caption=="Controller"),None)
        self._closed = False
        self._pvs = {}
        self._scope_cache=None
        self._scope_deadline=0.0
        self._rendered_names=set()
        self._detail_deadline=0.0
        self._encoder_state_cache=None
        self._gui_timings=deque(maxlen=100)
        self._gui_previous_tick=None
        self._gui_timing_deadline=0.0
        self._labels = {}
        self._started = time.monotonic()
        self._demo_motion={True:DemoMotion(10),False:DemoMotion(15)}
        self._demo_tick_time=self._started
        self._overrides = {}
        self._demo_scenario="Normal"
        self._writes = set()
        self._enum_task = None
        from ecmc_axis_diagnostics import display_decimal_places
        self._precision_settings = QtCore.QSettings("ECMC", "AxisExpert")
        self._precision = display_decimal_places(self._precision_settings.value("decimalPlaces", 3))
        self._auto_precision = self._precision_settings.value("useIocPrec", True, type=bool)
        self._display_precisions = {}
        self._generation = 0
        self._edit_widgets = {}
        self._source_widgets = {}
        self._action_buttons = []
        self._position_task = None
        self._jog_task = None
        self._jog_button = None
        self._jog_native = None
        self._jog_stops = set()
        self._jog_buttons = []
        self._motion_widgets = []
        self._overview = None
        self._encoder_homing = None
        self._encoder_overview = None
        self._status_icons = []
        self._msta_icons = []
        self._stop_pool = QtCore.QThreadPool(self)
        self._stop_pool.setMaxThreadCount(1)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4,4,4,4)
        layout.setSpacing(2)
        title = QtWidgets.QLabel(f"Axis {axis_id} — {base}")
        title.setWordWrap(True)
        header=QtWidgets.QHBoxLayout()
        header.addWidget(title,1)
        self.asyn_group = AsynGroupLabel(self)
        header.addWidget(self.asyn_group)
        self._asyn_group_target = (base + "-",) if not demo else None
        self._asyn_group_requested = False
        self.asyn_group.setVisible(self._asyn_group_target is not None)
        self.interface = QtWidgets.QComboBox()
        self.interface.addItem("ECMC native interface","native")
        self.interface.addItem("EPICS motor record","motor")
        self.interface.setCurrentIndex(1 if interface == "motor" else 0)
        self.interface.setMaximumWidth(210)
        self.settings_button=QtWidgets.QToolButton()
        self.settings_button.setText('Settings')
        self.settings_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.settings_menu=QtWidgets.QMenu(self.settings_button)
        self.settings_button.setMenu(self.settings_menu)
        self.extra_button=QtWidgets.QToolButton()
        self.extra_button.setText("Extra information")
        self.extra_button.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        self.extra_menu=QtWidgets.QMenu(self.extra_button)
        self.extra_button.setMenu(self.extra_menu)
        header.addWidget(self.extra_button)
        header.addWidget(self.settings_button)
        layout.addLayout(header)
        self.status = QtWidgets.QLabel("Paused")
        self.status.hide()
        self.settings_button.setToolTip("Axis settings and connection status")
        self.alarm_summary = AlarmSummary(fixed_lines=1)
        layout.addWidget(self.alarm_summary)
        diagnose_action=self.extra_menu.addAction("Motion diagnosis…")
        diagnose_action.triggered.connect(lambda checked=False:self._open_motion_diagnosis())
        self.gui_timing_label=QtWidgets.QLabel("")
        self.gui_timing_label.hide()
        layout.addWidget(self.gui_timing_label)
        self.arm = QtWidgets.QCheckBox("Enable writes")
        self._write_protected = False
        self.arm.setChecked(True)
        self.arm.setToolTip("Enable or disable local writes. STOP and KILL do not change this setting. Navigator write protection overrides this control.")
        self.arm.toggled.connect(self._update_controls)
        self.arm.toggled.connect(lambda on: None if on else self._release_jog())
        precision = QtWidgets.QSpinBox()
        precision.setRange(0,15)
        precision.setValue(self._precision)
        precision.setToolTip("Decimal places for manual override and missing IOC PREC")
        auto_precision = QtWidgets.QCheckBox("Use IOC PREC")
        auto_precision.setChecked(self._auto_precision)
        precision.setEnabled(not self._auto_precision)
        auto_precision.toggled.connect(precision.setDisabled)
        auto_precision.toggled.connect(self._set_auto_precision)
        precision.valueChanged.connect(self._set_precision)
        settings=QtWidgets.QWidget()
        form=QtWidgets.QFormLayout(settings)
        form.setContentsMargins(8,4,8,4)
        form.addRow('Interface',self.interface)
        form.addRow(self.arm)
        form.addRow(auto_precision)
        gui_timing=QtWidgets.QCheckBox('GUI timing diagnostics')
        gui_timing.toggled.connect(self._toggle_gui_timing)
        form.addRow(gui_timing)
        form.addRow('Decimal places',precision)
        action=QtWidgets.QWidgetAction(self.settings_menu)
        action.setDefaultWidget(settings)
        self.settings_menu.addAction(action)
        if self.demo:
            scenarios=self.settings_menu.addMenu("Demo status")
            for name in ("Normal","Forward hard limit","Backward hard limit","Forward soft limit","Backward soft limit","Axis fault","Home switch","Not homed"):
                a=scenarios.addAction(name)
                a.triggered.connect(lambda checked=False,n=name:self._set_demo_scenario(n))
        self.stop_button = QtWidgets.QPushButton("STOP")
        self.stop_button.setSizePolicy(QtWidgets.QSizePolicy.Fixed,QtWidgets.QSizePolicy.Fixed)
        self.stop_button.setStyleSheet("QPushButton:enabled { font-weight: bold; color: #c43c3c; } QPushButton:disabled { color: palette(mid); }")
        self.stop_button.clicked.connect(self._stop_motion)
        self.kill_button = QtWidgets.QPushButton("KILL")
        self.kill_button.setToolTip("Disable drive and request stop (not a safety-rated emergency stop)")
        self.kill_button.setStyleSheet("QPushButton:enabled { font-weight: bold; color: #c43c3c; } QPushButton:disabled { color: palette(mid); }")
        self.kill_button.setSizePolicy(QtWidgets.QSizePolicy.Fixed,QtWidgets.QSizePolicy.Fixed)
        self.kill_button.clicked.connect(self._kill_motion)
        self.motion_feedback = QtWidgets.QLabel()
        self.motion_feedback.hide()
        self.motion_feedback.setWordWrap(True)
        self.motion_feedback.setStyleSheet('color: #b7791f;')
        self.motion_feedback.setSizePolicy(QtWidgets.QSizePolicy.Ignored,QtWidgets.QSizePolicy.Fixed)
        self.motion_feedback.setFixedHeight(self.motion_feedback.fontMetrics().lineSpacing()*2+4)
        self.body=QtWidgets.QWidget()
        self.body_layout=QtWidgets.QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0,0,0,0)
        self.body_layout.setSpacing(3)
        layout.addWidget(self.body,1)
        if actions:self.extra_menu.addSeparator()
        for caption,action in actions:
            item=self.extra_menu.addAction("Scan" if caption=="Tuning" else caption)
            item.triggered.connect(lambda checked=False, action=action: action())
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(200)
        self.timer.timeout.connect(self._tick)
        self.interface.currentIndexChanged.connect(self._rebuild)
        self._rebuild()
        QtWidgets.QApplication.instance().applicationStateChanged.connect(self._jog_app_state)

    def set_write_protected(self, protected):
        self._write_protected = bool(protected)
        if protected:
            self._release_jog()
            if self._position_task is not None:
                self._position_task.cancelled.set()
        self.arm.setEnabled(not protected)
        self.arm.setChecked(not protected)
        self._update_controls()

    def _open_motion_diagnosis(self):
        from ecmc_motion_diagnosis_panel import MotionDiagnosis
        if self._diagnosis_popup is not None:
            self._diagnosis_popup.show()
            self._diagnosis_popup.raise_()
            self._diagnosis_popup.activateWindow()
            return
        context={}
        popup=MotionDiagnosis(self.base,motor=self.interface.currentData()=="motor",context=context,
                              demo_value=self._demo_value if self.demo else None,
                              on_plot=None if self.demo else self.on_plot,parent=self,
                              context_loader=self.diagnosis_context_loader)
        self._diagnosis_popup=popup
        popup.destroyed.connect(lambda *_:setattr(self,"_diagnosis_popup",None))
        popup.show()

    def _rebuild(self,*_):
        if self._diagnosis_popup is not None:
            self._diagnosis_popup.close()
        self._release_jog()
        self._generation += 1
        self._stop()
        self._labels = {}
        self._encoder_homing = None
        self._encoder_overview = None
        self._controller_live={}
        self.home_selector = None
        self.home_status = None
        self.home_indicators = None
        self._edit_widgets = {}
        self._source_widgets = {}
        self._action_buttons = []
        root = QtWidgets.QWidget()
        outer = QtWidgets.QHBoxLayout(root)
        outer.setContentsMargins(4,4,4,4)
        outer.setSpacing(6)
        left=QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(left)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(2)
        outer.addWidget(left,1)
        side=QtWidgets.QScrollArea()
        side.setWidgetResizable(True)
        side.setFrameShape(QtWidgets.QFrame.NoFrame)
        side.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        side.setFixedWidth(220)
        side_content=QtWidgets.QWidget()
        side_layout=QtWidgets.QVBoxLayout(side_content)
        side_layout.setContentsMargins(2,0,3,0)
        side_layout.setSpacing(4)
        side.setWidget(side_content)
        outer.addWidget(side,0)
        native = self.interface.currentData() == "native"
        editable = NATIVE_EDIT if native else MOTOR_EDIT
        self._overview = CompactAxisPositionBar(native,self._stage_target,self._edit_graph_limit)
        self._status_icons = []
        self._msta_icons = []
        status_box=QtWidgets.QGroupBox("Axis status")
        overview_row = QtWidgets.QVBoxLayout(status_box)
        overview_row.setContentsMargins(6,4,6,4)
        overview_row.setSpacing(1)
        side_layout.addWidget(status_box,1)
        self._side_sources={}
        states = (("Enabled","⏻","-EnaAct",False),("Homed","⌂","-Homed",False),
                  ("Moving","↔","-Moving",False),("At target","◎","-AtTarget",False),
                  ("RT","◷","-InRT",False),("Error","!","-ErrId",True)) if native else (
                  ("Enable cmd","⏻",".CNEN",False),("Done","◎",".DMOV",False),
                  ("Homed","⌂","msta:Homed",False),("Moving","↔","msta:Moving",False),
                  ("Problem","!","msta:Problem",True),("Comm","!","msta:Communication error",True))
        if native:
            states += (("Busy","●","-Busy",False),("Blocked","●","-Blocked",True),
                       ("Forward interlock","●","-SumIlockFwd",True),("Backward interlock","●","-SumIlockBwd",True),
                       ("Forward hard limit","●","-LimFwd",True),("Backward hard limit","●","-LimBwd",True),
                       ("Forward soft limit","●","-SftLimFwdIlock",True),("Backward soft limit","●","-SftLimBwdIlock",True),
                       ("Warning","●","-WrnId",True))
        else:
            states += (("High limit","●",".HLS",True),("Low limit","●",".LLS",True),("Limit violation","●",".LVIO",True))
        for caption,glyph,key,bad in states:
            icon = AxisStatusIcon(caption,"●",key,bad)
            font=icon.font()
            font.setPointSize(max(9,font.pointSize()-1))
            icon.setFont(font)
            self._status_icons.append(icon)
            icon.setSizePolicy(QtWidgets.QSizePolicy.Preferred,QtWidgets.QSizePolicy.Expanding)
            overview_row.addWidget(icon,1)
            if not key.startswith("msta:"):
                icon.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
                icon.customContextMenuRequested.connect(lambda pos,w=icon,pv=self.base+key:self._menu(w,pos,pv))
        if native:
            source_grid=QtWidgets.QGridLayout()
            source_grid.setContentsMargins(0,3,0,0)
            source_grid.setSpacing(2)
            for row,(caption,key) in enumerate((("Trj.Src","-TrjSrcTyp-RB"),("Enc.Src","-EncSrcTyp-RB"))):
                name=QtWidgets.QLabel(caption)
                value=QtWidgets.QLabel("—")
                name.setFont(font)
                value.setFont(font)
                name.setContentsMargins(3,0,0,0)
                value.setAlignment(QtCore.Qt.AlignRight|QtCore.Qt.AlignVCenter)
                value.setContentsMargins(0,0,3,0)
                name.setToolTip("Trajectory source" if key=="-TrjSrcTyp-RB" else "Encoder source")
                value.setToolTip(self.base+key)
                value.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
                value.customContextMenuRequested.connect(lambda pos,w=value,pv=self.base+key:self._menu(w,pos,pv))
                source_grid.addWidget(name,row,0)
                source_grid.addWidget(value,row,1)
                self._side_sources[key]=value
            overview_row.addLayout(source_grid)
        self.position_summary = QtWidgets.QWidget()
        summary_grid = QtWidgets.QGridLayout(self.position_summary)
        summary_grid.setContentsMargins(2,0,2,0)
        summary_grid.setSpacing(3)
        self._summary_values = {}
        self._summary_captions = {}
        summary_fields = (('Actual','-PosAct'),('Target','-TgtPosCmd'),('Velocity','-VelAct'),('Following error','-PosErr')) if native else (('Actual','.RBV'),('Target','.VAL'),('Velocity setting','.VELO'))
        for i,(caption,suffix) in enumerate(summary_fields):
            label = QtWidgets.QLabel(caption)
            value = QtWidgets.QLabel('—')
            font = value.font()
            font.setPointSize(max(13,font.pointSize()+2) if i<2 else max(10,font.pointSize()))
            font.setBold(True)
            value.setFont(font)
            if i<2:
                value.setStyleSheet('color: '+('#287bc0' if i==0 else '#26804b'))
            summary_grid.addWidget(label,0,i)
            summary_grid.addWidget(value,1,i)
            summary_grid.setColumnStretch(i,1)
            value.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            value.customContextMenuRequested.connect(lambda pos,w=value,pv=self.base+suffix:self._menu(w,pos,pv))
            self._summary_values[suffix] = value
            self._summary_captions[suffix] = (label,caption)
        overview_card=QtWidgets.QWidget()
        overview_layout=QtWidgets.QVBoxLayout(overview_card)
        overview_layout.setContentsMargins(3,1,3,1)
        overview_layout.setSpacing(2)
        overview_layout.addWidget(self.position_summary)
        self._overview.setToolTip('Travel range and limit status; click to stage a target when limits are available.')
        self._live_trend = LivePositionTrend(native)
        trend_row=QtWidgets.QHBoxLayout()
        selector=QtWidgets.QComboBox()
        selector.addItems(["Position","Following error","Velocity"] if native else ["Position"])
        selector.currentTextChanged.connect(self._live_trend.set_mode)
        overview_layout.addWidget(self._overview)
        overview_card.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        layout.addWidget(overview_card,0)
        command = QtWidgets.QWidget()
        command_grid = QtWidgets.QGridLayout(command)
        command_grid.setContentsMargins(0,0,0,0)
        command_grid.setSpacing(2)
        self.move_mode = QtWidgets.QComboBox()
        self.move_mode.addItem("Absolute","abs")
        self.move_mode.setToolTip("Absolute position, relative distance or continuous velocity")
        self.move_mode.addItem("Relative","rel")
        self.move_mode.addItem("Velocity","vel")
        self.move_mode.setFixedWidth(105)
        self._draft_dirty = set()
        self.move_target = QtWidgets.QLineEdit()
        self.move_target.setPlaceholderText("Position")
        self.move_target.setToolTip("Absolute position or relative distance; edit or click the travel graphic to stage a target.")
        self.move_target.setFixedWidth(115)
        self.move_target.textChanged.connect(self._refresh_draft)
        self.move_target.textEdited.connect(self._target_edited)
        self.move_mode.currentIndexChanged.connect(self._refresh_draft)
        self.move_mode.currentIndexChanged.connect(self._mode_changed)
        self.move_mode.currentIndexChanged.connect(lambda *_:self._target_caption.setText({"abs":"Target","rel":"Distance","vel":"Target"}.get(self.move_mode.currentData(),"Target")))
        self.move_velocity = QtWidgets.QLineEdit()
        self.move_velocity.setPlaceholderText("Velocity")
        self.move_velocity.textEdited.connect(lambda *_:self._draft_dirty.add("velocity"))
        self.move_velocity.setFixedWidth(80)
        self.move_button = QtWidgets.QPushButton("▶ Move")
        self.move_button.setStyleSheet("QPushButton:enabled { font-weight: bold; color: #26804b; } QPushButton:disabled { color: palette(mid); }")
        self.move_button.setSizePolicy(QtWidgets.QSizePolicy.Fixed,QtWidgets.QSizePolicy.Fixed)
        self.move_button.clicked.connect(self._move)
        command_grid.addWidget(QtWidgets.QLabel('Mode'),0,0)
        self._target_caption=QtWidgets.QLabel('Target / distance')
        command_grid.addWidget(self._target_caption,0,1)
        command_grid.addWidget(QtWidgets.QLabel('Velocity'),0,2)
        command_grid.addWidget(self.move_mode,1,0)
        command_grid.addWidget(self.move_target,1,1)
        command_grid.addWidget(self.move_velocity,1,2)
        command_grid.addWidget(QtWidgets.QLabel("Tweak"),0,3)
        command_grid.addWidget(QtWidgets.QLabel("Enable"),0,4)
        command_grid.setColumnStretch(6,1)
        self._motion_widgets = [self.move_mode,self.move_target,self.move_velocity,self.move_button]
        self.move_velocity.setToolTip("Target velocity")
        self.move_target.setAccessibleName("Target position or distance")
        self.move_velocity.setAccessibleName("Target velocity")
        advanced=QtWidgets.QWidget()
        advanced_layout=QtWidgets.QVBoxLayout(advanced)
        advanced_layout.setContentsMargins(0,0,0,0)
        advanced_layout.setSpacing(2)
        action_row = QtWidgets.QHBoxLayout()
        action_row.setSpacing(4)
        tweak_row = QtWidgets.QHBoxLayout()
        tweak_row.setSpacing(2)
        self.tweak_suffix = "-TwkDstCmd" if native else ".TWV"
        self.tweak_value = QtWidgets.QLineEdit()
        self.tweak_value.setFixedWidth(76)
        self._tweak_dirty = False
        self.tweak_value.textEdited.connect(self._mark_tweak_dirty)
        self.tweak_value.setPlaceholderText("Distance")
        self.tweak_value.setToolTip(self.base+self.tweak_suffix+" — Enter or leave the field to write the distance without moving")
        self.tweak_value.editingFinished.connect(self._apply_tweak_value)
        self._motion_widgets.append(self.tweak_value)
        self._tweak_buttons = []
        self.enable_button=BooleanValue(lambda old,new:self._write("-EnaCmd" if native else ".CNEN",(new,)))
        self.enable_button.setFixedWidth(76)
        self.enable_button.setToolTip(self.base+("-EnaCmd-RB" if native else ".CNEN"))
        available = {caption:(suffix,values) for caption,suffix,values in
                     (NATIVE_ACTIONS if native else MOTOR_ACTIONS)}
        for caption,short in (("Tweak −","◀ Tweak"),("Tweak +","Tweak ▶"),
                              ("Home reverse","Home −"),("Home forward","Home +"),
                              ("Reset error","↻ Reset")):
            if caption not in available and not (native and caption=="Home reverse"):
                continue
            button = QtWidgets.QPushButton(short)
            button.setStyleSheet("QPushButton:pressed { background-color: #26804b; color: white; }")
            button.setAccessibleName(caption)
            button.setSizePolicy(QtWidgets.QSizePolicy.Fixed,QtWidgets.QSizePolicy.Fixed)
            button.setToolTip(caption)
            if native and caption == "Home reverse":
                button.setText("Home")
                button.setAccessibleName("Home configured procedure")
                button.setToolTip("Home using configured ECMC procedure")
                button.clicked.connect(self._home)
                self._action_buttons.append(button)
            elif caption in available:
                suffix,values = available[caption]
                button.clicked.connect(lambda checked=False,suffix=suffix,values=values: self._write(suffix,values))
                self._action_buttons.append(button)
            else:
                button.setEnabled(False)
                button.setToolTip(caption+" unavailable in this interface")
            if caption=="Reset error":
                reset_button=button
            elif caption.startswith("Tweak"):
                button.setText("◀" if caption == "Tweak −" else "▶")
                button.setFixedWidth(29)
                self._tweak_buttons.append(button)
                tweak_row.addWidget(button)
                if caption=="Tweak −":
                    tweak_row.addWidget(self.tweak_value)
            else:
                action_row.addWidget(button)
        command_grid.addLayout(tweak_row,1,3)
        command_grid.addWidget(self.enable_button,1,4)
        command_grid.addWidget(self.move_button,1,5)
        controls_box=QtWidgets.QGroupBox("Motion control")
        controls_grid=QtWidgets.QGridLayout(controls_box)
        controls_grid.setContentsMargins(5,4,5,4)
        controls_grid.setSpacing(3)
        controls_grid.addWidget(self.stop_button,0,0)
        controls_grid.addWidget(self.kill_button,0,1)
        if native:controls_grid.addWidget(reset_button,1,0,1,2)
        side_layout.addWidget(controls_box)
        action_row.addStretch()
        advanced_layout.addLayout(action_row)
        jog_row=QtWidgets.QHBoxLayout()
        self.jog_speed=QtWidgets.QLineEdit()
        self.jog_speed.setPlaceholderText("Jog speed")
        self.jog_speed.setMaximumWidth(90)
        jog_row.setSpacing(3)
        jog_row.addWidget(QtWidgets.QLabel("Jog (hold)"))
        jog_row.addWidget(self.jog_speed)
        self._jog_buttons=[]
        for direction,title in ((-1,"◀ Jog"),(1,"Jog ▶")):
            button=QtWidgets.QPushButton(title)
            button.setAutoRepeat(False)
            button.setFocusPolicy(QtCore.Qt.NoFocus)
            button.setStyleSheet("QPushButton:pressed { background-color: #26804b; color: white; }")
            button.setToolTip("Hold to move; release to request stop. Not a safety-rated dead-man control.")
            button.pressed.connect(lambda d=direction,b=button:self._press_jog(d,b))
            button.released.connect(self._release_jog)
            button.installEventFilter(self)
            self._jog_buttons.append(button)
            jog_row.addWidget(button)
        jog_row.addStretch()
        advanced_layout.addLayout(jog_row)
        more=QtWidgets.QToolButton()
        more.setText("Jog / Home")
        more.setCheckable(True)
        more.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        more.setArrowType(QtCore.Qt.RightArrow)
        def show_advanced(on):
            if not on: self._release_jog()
            advanced.setVisible(on)
            more.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        more.toggled.connect(show_advanced)
        more_row=QtWidgets.QHBoxLayout()
        more_row.addWidget(more)
        more_row.addStretch()
        trend_toggle=QtWidgets.QToolButton()
        trend_toggle.setText("Mini trend")
        trend_toggle.setCheckable(True)
        trend_toggle.setChecked(True)
        trend_toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
        trend_toggle.setArrowType(QtCore.Qt.RightArrow)
        trend_row.addWidget(trend_toggle)
        trend_row.addStretch()
        if self.on_plot:
            trend = QtWidgets.QPushButton('Trend position')
            trend.setToolTip('Actual and target position on the same plot')
            trend.clicked.connect(lambda checked=False: self._trend_position())
            trend_row.addWidget(trend)
        if native:
            trend_row.addWidget(selector)
            selector.hide()
        def show_trend(on):
            self._live_trend.setVisible(on)
            selector.setVisible(on and native)
            trend_toggle.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow)
        trend_toggle.toggled.connect(show_trend)
        overview_layout.addLayout(trend_row)
        overview_layout.addWidget(self._live_trend)
        overview_layout.addWidget(command)
        overview_layout.addLayout(more_row)
        overview_layout.addWidget(advanced)
        overview_layout.addWidget(self.motion_feedback)
        show_trend(True)
        advanced.hide()
        self.jog_speed.setToolTip("Independent jog speed; initially follows the IOC velocity setting until edited.")
        self.jog_speed.textEdited.connect(lambda *_:self._draft_dirty.add("jog_speed"))
        self.detail_tabs=BoundedTabWidget()
        self.detail_tabs.setUsesScrollButtons(True)
        self.detail_tabs.setMinimumHeight(160)
        self.detail_tabs.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)
        layout.addWidget(self.detail_tabs,1)
        pages={}
        for title in (("Encoders","Homing","Limits","Trajectory","Controller","Diagnostics") if native else ("Limits","Diagnostics")):
            page=QtWidgets.QWidget()
            page_layout=QtWidgets.QVBoxLayout(page)
            page_layout.setContentsMargins(2,2,2,2)
            page_layout.setSizeConstraint(QtWidgets.QLayout.SetMinimumSize)
            pages[title]=page_layout
            page_scroll=QtWidgets.QScrollArea()
            page_scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
            page_scroll.setWidgetResizable(True)
            page_scroll.setWidget(page)
            self.detail_tabs.addTab(page_scroll,title)
        from ecmc_axis_readiness_panel import AxisReadiness
        self._readiness=AxisReadiness(self.base,native,None if self.demo else self.on_plot)
        self.detail_tabs.addTab(self._readiness,"Readiness")
        if native:
            self._encoder_overview=EncoderOverview(self.base,demo=self.demo,on_plot=self.on_plot,on_select=self._select_encoder_mode)
            self._encoder_overview.set_precision(self._auto_precision, self._precision)
            pages["Encoders"].addWidget(self._encoder_overview)
        for index,(group,rows) in enumerate(axis_signals(self.base,self.interface.currentData())):
            if group=="Controller":
                pages["Controller"].addWidget(self._build_controller_page(rows))
                continue
            box = QtWidgets.QWidget() if group=="Encoder source" else QtWidgets.QGroupBox(group)
            grid = QtWidgets.QGridLayout(box)
            grid.setContentsMargins(4,2,4,2)
            grid.setHorizontalSpacing(4)
            grid.setVerticalSpacing(1)
            soft = group == "ECMC soft limits"
            binary = {pv for _,pv in rows if pv[len(self.base):] in BOOL_STATUS or pv[len(self.base):] in BOOL_COMMANDS}
            messages = {"-MsgTxt","-IlockTxt"}
            numeric = {pv for _,pv in rows if pv not in binary and pv[len(self.base):] not in messages}
            split = bool(binary and numeric and not soft)
            if split:
                for col,heading in ((0,"Status / commands"),(2,"Values / settings")):
                    header=QtWidgets.QLabel(heading)
                    header.setStyleSheet("font-weight: bold; padding-bottom: 3px;")
                    grid.addWidget(header,0,col,1,2)
            if soft:
                grid.addWidget(QtWidgets.QLabel("Backward"),0,1)
                grid.addWidget(QtWidgets.QLabel("Forward"),0,2)
                for j,caption in enumerate(("Position (dial)","Enabled","Interlock","Enable cmd"),1):
                    grid.addWidget(QtWidgets.QLabel(caption),j,0)
            bit_row=value_row=1 if split else 0
            text_rows=[]
            for i,(label,pv) in enumerate(rows):
                suffix = pv[len(self.base):]
                short_labels={"Actual setpoint":"Setpoint","Acceleration command":"Acceleration","Deceleration command":"Deceleration","Enable command RB":"Enable RB","Enable command":"Enable cmd","Safety velocity maximum":"Safety max. velocity","Safety velocity restriction":"Safety velocity limit","Selected encoder RB":"Encoder selected","Encoder selection mode":"Selection mode","Motion command":"Command","Sequence state":"Sequence","Interlock text":"Interlock"}
                name = QtWidgets.QLabel(short_labels.get(label,label))
                name.setToolTip(label+" · "+pv)
                name.setWordWrap(True)
                if suffix in SOURCE_COMMANDS:
                    value = SignalValue('—',lambda suffix=suffix:self._select_source(suffix))
                    self._source_widgets[suffix]=value
                elif suffix in BOOL_COMMANDS:
                    value = BooleanValue(lambda old,new,pv=pv: self._toggle_boolean(pv,old,new))
                elif suffix in BOOL_STATUS:
                    alarm = suffix in ("-Blocked","-SumIlockFwd","-SumIlockBwd",".LVIO","-SftLimFwdIlock","-SftLimBwdIlock")
                    limit = suffix in ("-LimFwd","-LimBwd",".HLS",".LLS")
                    value = BooleanStatus("#c43c3c" if limit or (alarm and suffix not in ("-SftLimFwdIlock","-SftLimBwdIlock",".LVIO")) else "#b7791f" if alarm else "#26804b", "Active" if alarm or limit else "On", "OK" if alarm or limit else "Off")
                else:
                    value = SignalValue("—",lambda pv=pv: self._edit(pv))
                value.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
                value.setToolTip(pv)
                if suffix in editable or suffix in BOOL_COMMANDS or suffix in MOTION_ENUMS:
                    self._edit_widgets[pv] = value
                if (suffix in self._summary_values and suffix not in editable and group.startswith("Motion")) or (group.startswith("Motion") and suffix in ("-TgtPosCmd.EGU",".EGU")):
                    name.deleteLater()
                    value.setParent(box)
                    value.hide()
                elif soft:
                    locations = {"-CfgDLLM":(1,1),"-CfgDHLM":(1,2),"-SftLimBwdEna-RB":(2,1),"-SftLimFwdEna-RB":(2,2),"-SftLimBwdIlock":(3,1),"-SftLimFwdIlock":(3,2),"-SftLimBwdEna":(4,1),"-SftLimFwdEna":(4,2)}
                    row,col = locations[suffix]
                    grid.addWidget(value,row,col)
                    name.deleteLater()
                elif suffix in messages:
                    text_rows.append((name,value))
                    value.setWordWrap(True)
                    value.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
                elif pv in binary:
                    value.setFixedWidth(80)
                    grid.addWidget(name,bit_row,0)
                    grid.addWidget(value,bit_row,1,QtCore.Qt.AlignLeft)
                    bit_row+=1
                else:
                    col=2 if split else 0
                    grid.addWidget(name,value_row,col)
                    grid.addWidget(value,value_row,col+1)
                    value_row+=1
                value.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
                value.customContextMenuRequested.connect(lambda pos,v=value,pv=pv: self._menu(v,pos,pv))
                self._labels[pv] = value
            for offset,(name,value) in enumerate(text_rows):
                row=max(bit_row,value_row)+offset
                grid.addWidget(name,row,0)
                grid.addWidget(value,row,1,1,3 if split else 1)
            grid.setColumnStretch(1,0 if binary and not soft else 1)
            grid.setColumnStretch(0,1 if binary and not soft else 0)
            grid.setAlignment(QtCore.Qt.AlignTop)
            if soft:
                grid.setColumnStretch(2,1)
            elif split:
                grid.setColumnStretch(2,1)
                grid.setColumnStretch(3,1)
            if group == "Homing":
                home_row=QtWidgets.QHBoxLayout()
                self.home_selector=QtWidgets.QComboBox()
                self.home_selector.addItem("Use current IOC procedure",None)
                for number,caption in HOME_PROCEDURES:
                    self.home_selector.addItem(f"{number}: {caption}",number)
                home_row.addWidget(self.home_selector,1)
                home=QtWidgets.QPushButton("Home axis")
                home.clicked.connect(lambda checked=False:self._home(self.home_selector.currentData()))
                self._action_buttons.append(home)
                home_row.addWidget(home)
                grid.addLayout(home_row,grid.rowCount(),0,1,4)
                self.home_status=QtWidgets.QLabel("Homing status unavailable")
                self.home_status.setWordWrap(True)
                grid.addWidget(self.home_status,grid.rowCount(),0,1,4)
                self.home_indicators=HomingIndicators()
                grid.addWidget(self.home_indicators,grid.rowCount(),0,1,4)
                self._encoder_homing = EncoderHomingPanel(self.base,demo=self.demo,on_plot=self.on_plot)
                self._encoder_homing.set_precision(self._auto_precision, self._precision)
                grid.addWidget(self._encoder_homing,grid.rowCount(),0,1,4)
            tab=("Motion" if group.startswith("Motion") else "Homing" if group=="Homing" else
                 "Limits" if group in ("Limits","ECMC soft limits","Interlocks") else
                 "Encoders" if group=="Encoder source" else group if group in ("Controller","Trajectory") else "Diagnostics")
            if tab=="Motion":
                # Retain readback widgets for subscriptions and PV context actions.
                box.setParent(root)
                box.hide()
            else:
                pages[tab].addWidget(box)
        if not native:
            toggle = QtWidgets.QToolButton()
            toggle.setText("Motor status bits (MSTA)")
            toggle.setCheckable(True)
            toggle.setToolButtonStyle(QtCore.Qt.ToolButtonTextBesideIcon)
            toggle.setArrowType(QtCore.Qt.RightArrow)
            details = QtWidgets.QWidget()
            bits = QtWidgets.QGridLayout(details)
            bits.setContentsMargins(4,2,4,2)
            for i,caption in enumerate(MSTA_BITS):
                icon = AxisStatusIcon(f"{i}: {caption}","●","msta:"+caption,
                                      caption in ("Problem","Slip/stall","Communication error","Plus limit","Minus limit"))
                self._msta_icons.append(icon)
                bits.addWidget(icon,i,0)
            toggle.toggled.connect(details.setVisible)
            toggle.toggled.connect(lambda on,b=toggle: b.setArrowType(QtCore.Qt.DownArrow if on else QtCore.Qt.RightArrow))
            pages["Diagnostics"].addWidget(toggle)
            pages["Diagnostics"].addWidget(details)
            details.hide()
        diagnosis=QtWidgets.QToolButton()
        diagnosis.setText("Diagnostics…")
        diagnosis.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        diagnosis.setMenu(self.extra_menu)
        diagnosis.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
        side_layout.addWidget(diagnosis)
        for page_layout in pages.values():
            page_layout.setSpacing(3)
            page_layout.addStretch()
        while self.body_layout.count():
            old=self.body_layout.takeAt(0).widget()
            if old is not None:
                old.hide()
                old.deleteLater()
        self.body_layout.addWidget(root,1)
        self.detail_tabs.currentChanged.connect(self._invalidate_scope)
        self._invalidate_scope()
        self._update_controls()
        self._start()

    def _build_controller_page(self,rows):
        box=QtWidgets.QWidget()
        layout=QtWidgets.QVBoxLayout(box)
        layout.setContentsMargins(3,2,3,2)
        layout.setSpacing(4)
        layout.addWidget(ControllerDiagram())
        values=QtWidgets.QGridLayout()
        values.setContentsMargins(0,0,0,0)
        values.setSpacing(3)
        for col,(caption,suffix) in enumerate((("Setpoint","-PosSet"),("Actual","-PosAct"),("Following error","-PosErr"))):
            values.addWidget(QtWidgets.QLabel(caption),0,col)
            value=QtWidgets.QLabel("—")
            value.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            value.customContextMenuRequested.connect(lambda pos,w=value,pv=self.base+suffix:self._menu(w,pos,pv))
            values.addWidget(value,1,col)
            values.setColumnStretch(col,1)
            self._controller_live[suffix]=value
        layout.addLayout(values)
        gains=QtWidgets.QGridLayout()
        gains.setContentsMargins(0,0,0,0)
        gains.setSpacing(3)
        captions={"Kp":"P · Kp","Ki":"I · Ki","Kd":"D · Kd"}
        for col,(caption,pv) in enumerate(rows):
            gains.addWidget(QtWidgets.QLabel(captions.get(caption,caption)),0,col)
            value=SignalValue("—",lambda pv=pv:self._edit(pv))
            value.setAlignment(QtCore.Qt.AlignRight|QtCore.Qt.AlignVCenter)
            value.setToolTip(pv)
            value.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
            value.customContextMenuRequested.connect(lambda pos,w=value,pv=pv:self._menu(w,pos,pv))
            self._labels[pv]=value
            self._edit_widgets[pv]=value
            gains.addWidget(value,1,col)
            gains.setColumnStretch(col,1)
        layout.addLayout(gains)
        actions=QtWidgets.QHBoxLayout()
        launch=QtWidgets.QPushButton("Open Controller App")
        launch.setEnabled(self._controller_action is not None and not self.demo)
        if self._controller_action is not None and not self.demo:
            launch.clicked.connect(lambda checked=False:self._controller_action())
        else:
            launch.setToolTip("Controller App is unavailable in demo mode or without a navigator launcher.")
        actions.addWidget(launch)
        if self._tuning_action is not None:
            tuning=QtWidgets.QPushButton("Tuning")
            tuning.clicked.connect(lambda checked=False:self._tuning_action())
            actions.addWidget(tuning)
        if self.on_plot:
            trend=QtWidgets.QPushButton("Trend signals")
            trend.clicked.connect(lambda checked=False:self.on_plot([self.base+s for s in ("-PosSet","-PosAct","-PosErr","-VelAct")],demo_value=self._demo_value if self.demo else None))
            actions.addWidget(trend)
        actions.addStretch()
        layout.addLayout(actions)
        return box

    def _mark_tweak_dirty(self,*_):
        self._tweak_dirty = True
        self._update_controls()

    def _apply_tweak_value(self):
        if not self._tweak_dirty or not self.tweak_value.isEnabled() or not self.isVisible() or self._write_protected or not self.arm.isChecked() or self._writes or self._closed:
            return
        try:
            value=float(self.tweak_value.text())
            if not math.isfinite(value) or value<=0:
                raise ValueError()
        except ValueError:
            self.tweak_value.setToolTip("Enter a finite positive tweak distance")
            return
        self._tweak_dirty = False
        self._write(self.tweak_suffix,(value,))
        self._update_controls()

    def _update_controls(self,*_):
        armed = not self._write_protected and self.arm.isChecked() and self.isVisible() and not self._writes and self._enum_task is None and not self._closed and self._jog_native is None and not self._jog_stops
        if hasattr(self,"enable_button"):
            self.enable_button.set_editable(armed and self.enable_button.value is not None)
        for b in self._action_buttons + self._motion_widgets:
            b.setEnabled(armed)
        if hasattr(self,"_tweak_buttons"):
            for button in self._tweak_buttons:
                button.setEnabled(armed and not self._tweak_dirty)
        self.interface.setEnabled(not self._writes and self._jog_native is None and not self._jog_stops)
        for button in self._jog_buttons:
            button.setEnabled(armed or button is self._jog_button)
        if hasattr(self,"jog_speed"): self.jog_speed.setEnabled(armed)
        if self._overview is not None:
            self._overview.set_armed(armed)
        for w in self._source_widgets.values():
            w.set_editable(armed and w.text() in ("Internal","PLC"))
        for pv,w in self._edit_widgets.items():
            available = w.value is not None if isinstance(w,BooleanValue) else w.text() != "—"
            w.set_editable(armed and available)
            w.setCursor(QtCore.Qt.PointingHandCursor if armed and available else QtCore.Qt.ArrowCursor)

    def _select_source(self,suffix):
        if not self.arm.isChecked() or self._writes or self._enum_task is not None or not self.isVisible() or self.interface.currentData()!="native":
            return False
        widget=self._source_widgets.get(suffix)
        if widget is None or widget.text() not in ("Internal","PLC"):
            return False
        choice,ok=QtWidgets.QInputDialog.getItem(self,"Select source",self.base+SOURCE_COMMANDS[suffix],
                ["Internal","PLC"],int(widget.text()=="PLC"),False)
        if not ok: return True
        mode=int(choice=="PLC")
        if not self.arm.isChecked() or self._writes or not self.isVisible() or self.interface.currentData()!="native":
            return True
        if self.demo:
            if any(self._demo_value(self.base+k)!=0 for k in ("-EnaAct","-EnaCmd-RB","-Busy","-Moving")):
                QtWidgets.QMessageBox.warning(self,"Source selection","Disable drive before changing source")
            else:
                self._overrides[suffix]=mode
                self._tick()
            return True
        if QtWidgets.QMessageBox.question(self,"Confirm source change",f"Select {choice}? Verify the external feedback/setpoint before enabling.",
                QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,QtWidgets.QMessageBox.No)==QtWidgets.QMessageBox.Yes:
            if self.arm.isChecked() and not self._writes and self.isVisible() and self.interface.currentData()=="native":
                self._launch_position_task(SourceModeTask(self.base,suffix,mode))
        return True

    def _target_edited(self,*_):
        self._draft_dirty.add('target')
        self._refresh_draft()

    def _refresh_draft(self,*_):
        if self._overview is not None and hasattr(self,"move_target"):
            self._overview.set_pending(self.move_target.text() if self.move_mode.currentData()=="abs" and "target" in self._draft_dirty else None)

    def _stage_target(self,value):
        if not self.arm.isChecked() or self._writes or self._enum_task is not None or not self.isVisible() or self._jog_native is not None or self._jog_stops:
            return
        self.move_mode.setCurrentIndex(0)
        self._draft_dirty.add('target')
        self.move_target.setText(self._format_display("-TgtPosCmd" if self.interface.currentData()=="native" else ".VAL", value))
        self.move_target.setCursorPosition(0)
        if not self.move_velocity.text():
            suffix = "-TgtVelCmd" if self.interface.currentData()=="native" else ".VELO"
            label = self._labels.get(self.base+suffix)
            if label is not None and label.text()!="—":
                self.move_velocity.setText(label.text())

    def _edit_graph_limit(self,suffix):
        self._edit(self.base+suffix)

    def _edit(self,pv):
        if not self.arm.isChecked() or self._writes or not self.isVisible() or pv not in self._edit_widgets or self._labels[pv].text()=="—":
            return False
        suffix = pv[len(self.base):]
        if suffix in MOTION_ENUMS:
            return self._select_motion_mode(pv)
        text,ok = QtWidgets.QInputDialog.getText(self,"Edit axis setting",pv,text=self._labels[pv].text())
        if ok:
            try:
                value = parse_write_value(text,"caTextEntry")
            except ValueError as ex:
                QtWidgets.QMessageBox.warning(self,"Invalid value",str(ex))
                return True
            self._write(suffix,(value,))
        return True

    def _set_auto_precision(self, enabled):
        self._auto_precision = bool(enabled)
        self._invalidate_scope()
        self._precision_settings.setValue("useIocPrec", self._auto_precision)
        self._propagate_precision()
        if self.isVisible():
            self._tick()

    def _precision_suffix(self, suffix):
        if self.interface.currentData() == "motor":
            return ".PREC" if suffix in (".RBV", ".VAL", ".VELO", ".ACCL", ".TWV", ".HLM", ".LLM") else None
        if suffix in ("-PosAct", "-PosSet", "-TgtPosCmd", "-PosErr", "-VelAct", "-TgtVelCmd",
                      "-AccCmd", "-DecCmd", "-TwkDstCmd", "-CfgDLLM", "-CfgDHLM",
                      "-Ctrl-Kp", "-Ctrl-Ki", "-Ctrl-Kd", "-SS1-VelMaxLim", "-SS1-VelRestLim"):
            return suffix + ".PREC"
        return None

    def _format_display(self, suffix, value):
        from ecmc_axis_diagnostics import format_engineering_value, display_decimal_places
        key = self._precision_suffix(suffix)
        if key is None:
            return format_axis_value(value)
        decimals = self._display_precisions.get(key) if self._auto_precision else None
        return format_engineering_value(value, display_decimal_places(decimals, self._precision))

    def _propagate_precision(self):
        for panel in (self._encoder_overview, self._encoder_homing):
            if panel is not None:
                panel.set_precision(self._auto_precision, self._precision)

    def _set_precision(self,value):
        self._precision = value
        self._precision_settings.setValue("decimalPlaces", value)
        self._propagate_precision()
        if self.isVisible():
            self._tick()

    def _toggle_boolean(self,pv,old,new):
        suffix = pv[len(self.base):]
        widget = self._edit_widgets.get(pv)
        if suffix not in BOOL_COMMANDS or not isinstance(widget,BooleanValue) or widget.value != old:
            return
        self._write(suffix,(new,))

    def _select_motion_mode(self,pv):
        if self._enum_task is not None:
            return False
        if self.demo:
            QtWidgets.QMessageBox.information(self,"Motion mode","Demo does not emulate IOC enum metadata.")
            return True
        task = EnumTask(pv,1.0)
        generation = self._generation
        self._enum_task = task
        def ready(choices,error):
            self._enum_task = None
            self._update_controls()
            if self._closed or generation != self._generation or not self.arm.isChecked() or not self.isVisible() or self.interface.currentData() != "native":
                return
            if error or not choices:
                QtWidgets.QMessageBox.warning(self,"Motion mode unavailable",error or "No enum labels")
                return
            labels = [f"{i}: {label}" for i,label in enumerate(choices)]
            current = self._labels[pv].text()
            try:
                index = int(current)
            except ValueError:
                index = choices.index(current) if current in choices else 0
            choice,ok = QtWidgets.QInputDialog.getItem(self,"Motion command",pv,labels,max(0,min(index,len(labels)-1)),False)
            if ok and generation == self._generation:
                self._write(pv[len(self.base):],(labels.index(choice),),enum=True)
        task.signals.finished.connect(ready)
        self._update_controls()
        QtCore.QThreadPool.globalInstance().start(task)
        return True

    def _select_encoder_mode(self,mode):
        if mode is None or self.interface.currentData()!="native" or not self.arm.isChecked() or self._writes or not self.isVisible():
            return
        if not self._encoder_overview.isVisible() or not self._encoder_overview.apply.isEnabled():
            return
        if self.demo:
            self._overrides["-EncMode-RB"]=mode
            self._overrides["-SetEncIdCmd-RB"]=mode or 1
            self._tick()
            return
        if QtWidgets.QMessageBox.question(self,"Encoder selection","Change encoder selection mode? Verify coordinate consistency before enabling the drive.",
                QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,QtWidgets.QMessageBox.No)!=QtWidgets.QMessageBox.Yes:
            return
        if self.arm.isChecked() and not self._writes and self.isVisible() and self.interface.currentData()=="native":
            self._launch_position_task(EncoderModeTask(self.base,mode))

    def _home(self,procedure=None):
        if isinstance(procedure,bool): procedure=None
        if self.interface.currentData()!="native" or not self.arm.isChecked() or self._writes or self._enum_task is not None or not self.isVisible():
            return
        if self.demo:
            if procedure is not None: self._overrides["-movHomCmd"]=procedure
            self._overrides["-Homed"]=1
            self._tick()
            return
        if not self.arm.isChecked() or self._writes or not self.isVisible() or self.interface.currentData()!="native":
            return
        self._launch_position_task(HomeTask(self.base,procedure))

    def _prefill_move(self,samples):
        native=self.interface.currentData()=="native"
        mode=self.move_mode.currentData()
        fields=[("velocity",self.move_velocity,"-TgtVelCmd" if native else ".VELO"),
                ("jog_speed",self.jog_speed,"-TgtVelCmd" if native else ".VELO")]
        if mode=="abs":
            fields.append(("target",self.move_target,"-TgtPosCmd" if native else ".VAL"))
        for key,field,suffix in fields:
            if key in self._draft_dirty or field.hasFocus():
                continue
            value=samples.get(suffix)
            try:
                valid=value is not None and math.isfinite(float(value))
            except (ValueError,TypeError,OverflowError):
                valid=False
            text=self._format_display(suffix,value) if valid else ""
            if field.text()!=text:
                field.setText(text)
                field.setCursorPosition(0)

    def _mode_changed(self,*_):
        self._draft_dirty.discard("target")
        self.move_target.clear()
        velocity_mode = self.move_mode.currentData()=="vel"
        self.move_target.setVisible(not velocity_mode)
        self.move_target.setPlaceholderText("Distance" if self.move_mode.currentData()=="rel" else "Position")
        self.move_velocity.setPlaceholderText("Signed velocity" if velocity_mode else "Velocity")
        self.move_button.setText("▶ Start" if velocity_mode else "▶ Move")

    def _move(self):
        if not self.arm.isChecked() or self._writes or self._enum_task is not None or not self.isVisible():
            return
        if self.move_mode.currentData()=="vel":
            self._start_velocity()
            return
        try:
            target = float(self.move_target.text())
            velocity = float(self.move_velocity.text())
            if not math.isfinite(target) or not math.isfinite(velocity) or velocity <= 0:
                raise ValueError()
        except ValueError:
            QtWidgets.QMessageBox.warning(self,"Invalid move","Enter a finite position and positive velocity.")
            return
        native = self.interface.currentData()=="native"
        relative = self.move_mode.currentData()=="rel"
        if self.demo:
            actual = self._demo_value(self.base+("-PosAct" if native else ".RBV"))
            target = actual+target if relative else target
            if self._demo_value(self.base+("-EnaAct" if native else ".CNEN"))!=1:
                return
            self._demo_motion[native].start(target,velocity)
            self._overrides.update({"-TgtPosCmd":target,"-TgtVelCmd":velocity} if native else {".VAL":target,".VELO":velocity})
            self._draft_dirty.clear()
            self._tick()
            return
        self._launch_position_task(PositionTask(self.base,native,relative,target,velocity))

    def _start_velocity(self):
        try:
            speed = float(self.move_velocity.text())
            if not math.isfinite(speed) or speed == 0:
                raise ValueError()
        except ValueError:
            QtWidgets.QMessageBox.warning(self,"Invalid velocity","Enter a nonzero signed velocity.")
            return
        native = self.interface.currentData()=="native"
        if self.demo:
            if self._demo_value(self.base+("-EnaAct" if native else ".CNEN"))!=1:
                return
            self._demo_motion[native].start(self._demo_motion[native].position,speed,continuous=True)
            self._tick()
            return
        if QtWidgets.QMessageBox.question(self,"Continuous motion",
                "Start continuous motion? Use STOP to end it.",
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        if not self.arm.isChecked() or self._writes or not self.isVisible() or native != (self.interface.currentData()=="native"):
            return
        self._launch_position_task(VelocityTask(self.base,native,speed))

    def _jog_app_state(self,state):
        if state!=QtCore.Qt.ApplicationActive:
            self._release_jog()

    def eventFilter(self,obj,event):
        if obj is self._jog_button and event.type() in (QtCore.QEvent.UngrabMouse,QtCore.QEvent.Hide,QtCore.QEvent.WindowDeactivate):
            self._release_jog()
        return super().eventFilter(obj,event)

    def _press_jog(self,direction,button):
        if self._jog_native is not None or self._jog_stops or self._writes or self._enum_task is not None or not self.arm.isChecked() or not self.isVisible() or self._closed:
            return
        try:
            speed=float(self.jog_speed.text())
            if not math.isfinite(speed) or speed<=0: raise ValueError()
        except ValueError:
            self.status.setText("Enter a positive jog speed")
            return
        native=self.interface.currentData()=="native"
        self._jog_native=native
        self._jog_button=button
        if self.demo:
            if self._demo_value(self.base+("-EnaAct" if native else ".CNEN"))!=1:
                self._release_jog()
                return
            model=self._demo_motion[native]
            model.start(model.position,direction*speed,continuous=True)
            self._update_controls()
            return
        task=VelocityTask(self.base,native,direction*speed)
        self._jog_task=task
        self._writes.add(task)
        def done(error):
            self._writes.discard(task)
            self._jog_task=None
            cancelled=task.cancelled.is_set()
            if cancelled or error:
                # A stop sent before the final start write completed may have
                # raced with it. Always send another stop after completion.
                self._release_jog()
                self._queue_jog_stop(native)
            if error and not cancelled and not self._closed:
                self.status.setText("Jog start not confirmed: "+error)
            if not self._closed: self._update_controls()
        task.signals.finished.connect(done)
        self._update_controls()
        QtCore.QThreadPool.globalInstance().start(task)

    def _queue_jog_stop(self,native):
        task=AxisWriteTask(self.base+"-StpCmd",(1,)) if native else MotorStopTask(self.base)
        self._jog_stops.add(task)
        def done(error):
            self._jog_stops.discard(task)
            if not self._closed:
                self._update_controls()
                if error:
                    self.arm.setChecked(False)
                    QtWidgets.QMessageBox.warning(self,"Jog stop not confirmed",error+"; verify axis motion immediately.")
        task.signals.finished.connect(done)
        self._stop_pool.start(task)

    def _release_jog(self):
        native=self._jog_native
        if native is None: return
        self._jog_native=None
        button=self._jog_button
        self._jog_button=None
        if button is not None: button.setDown(False)
        if self._jog_task is not None:
            self._jog_task.cancelled.set()
        if self.demo:
            self._demo_motion[native].stop()
        else:
            self._queue_jog_stop(native)
        if not self._closed: self._update_controls()

    def _launch_position_task(self,task):
        self.motion_feedback.clear()
        self.motion_feedback.hide()
        self.motion_feedback.setToolTip('')
        self._position_task = task
        self._writes.add(task)
        def done(error):
            self._writes.discard(task)
            self._position_task = None
            if not self._closed:
                self._update_controls()
                if error:
                    self.motion_feedback.setText(error)
                    self.motion_feedback.setToolTip(error)
                    self.motion_feedback.show()
                elif isinstance(task,PositionTask):
                    self._draft_dirty.clear()
                    self._refresh_draft()
        task.signals.finished.connect(done)
        self._update_controls()
        QtCore.QThreadPool.globalInstance().start(task)

    def cancel_pending_motion(self):
        self._release_jog()
        for model in self._demo_motion.values(): model.stop()
        if self._position_task is not None:
            self._position_task.cancelled.set()
        self._update_controls()

    def _kill_motion(self):
        self.cancel_pending_motion()
        native = self.interface.currentData()=="native"
        if self.demo:
            if native:
                self._overrides.update({"-EnaCmd":0,"-EnaCmd-RB":0,"-EnaAct":0,"-Moving":0,"-Busy":0})
            else:
                self._overrides.update({".CNEN":0,".DMOV":1})
            self._tick()
            return
        task = KillTask(self.base,native)
        self._writes.add(task)
        def done(error):
            self._writes.discard(task)
            if not self._closed:
                self._update_controls()
                if error:
                    QtWidgets.QMessageBox.warning(self,"Kill not fully confirmed",error)
        task.signals.finished.connect(done)
        self._update_controls()
        self._stop_pool.start(task)

    def _stop_motion(self):
        self._release_jog()
        for model in self._demo_motion.values(): model.stop()
        if self._position_task is not None:
            self._position_task.cancelled.set()
        self._write("-StpCmd" if self.interface.currentData()=="native" else ".STOP",(1,),stop=True)

    def _write(self,suffix,values,stop=False,enum=False):
        if self._closed or not self.isVisible() or (not stop and (not self.arm.isChecked() or self._writes or self._enum_task is not None or self._jog_native is not None or self._jog_stops)):
            return
        native = self.interface.currentData()=="native"
        pv = self.base+suffix
        if not stop:
            allowed = NATIVE_EDIT if native else MOTOR_EDIT
            actions = NATIVE_ACTIONS if native else MOTOR_ACTIONS
            if suffix not in allowed and not (suffix in BOOL_COMMANDS and suffix in ("-SftLimFwdEna","-SftLimBwdEna") and native and values in ((0,),(1,))) and not (enum and native and suffix in MOTION_ENUMS) and not any(suffix==s and tuple(values)==v for _,s,v in actions):
                return
            if not self.arm.isChecked() or not self.isVisible() or self._writes or native != (self.interface.currentData()=="native"):
                return
        if self.demo:
            self._overrides[suffix] = values[-1]
            if suffix in ("-SftLimFwdEna","-SftLimBwdEna"):
                self._overrides[suffix+"-RB"] = values[-1]
            if suffix=="-EnaCmd":
                self._overrides.update({"-EnaCmd-RB":values[-1],"-EnaAct":values[-1]})
            if suffix==".VAL" and self._demo_value(self.base+".CNEN")==1:
                self._demo_motion[False].start(values[-1],max(.001,abs(self._demo_value(self.base+".VELO"))))
            if suffix=="-ExeCmd":
                target=self._demo_value(self.base+"-TgtPosCmd")
                if self._demo_value(self.base+"-EnaAct")==1:
                    self._demo_motion[True].start(target,max(.001,abs(self._demo_value(self.base+"-TgtVelCmd"))))
            self._tick()
            return
        task = MotorStopTask(self.base) if stop and not native else WriteTask(pv,values[0],1.0,"caMenu") if enum else AxisWriteTask(pv,values)
        self._writes.add(task)
        def done(error):
            self._writes.discard(task)
            if not self._closed:
                self._update_controls()
                if error:
                    QtWidgets.QMessageBox.warning(self,"Axis write not confirmed",error)
        task.signals.finished.connect(done)
        self._update_controls()
        (self._stop_pool if stop else QtCore.QThreadPool.globalInstance()).start(task)

    def _trend_position(self):
        if self._axis_trend_action is not None and self.interface.currentData()=="native":
            self._axis_trend_action()
            return
        if self.on_plot:
            self.on_plot(position_trend_pvs(self.base, self.interface.currentData()),
                         demo_value=self._demo_value if self.demo else None)

    def _menu(self,widget,pos,pv):
        menu = QtWidgets.QMenu(self)
        if self.on_plot:
            action = menu.addAction("Trend PV")
            action.triggered.connect(lambda: self.on_plot([pv],demo_value=self._demo_value if self.demo else None))
            action = menu.addAction("Add PV to existing trend")
            action.triggered.connect(lambda: self.on_plot([pv], add=True, demo_value=self._demo_value if self.demo else None))
            action = menu.addAction("Trend actual / target position")
            action.triggered.connect(self._trend_position)
        action = menu.addAction("Copy PV name")
        action.triggered.connect(lambda: QtWidgets.QApplication.clipboard().setText(pv))
        if hasattr(menu,"exec"):
            menu.exec(widget.mapToGlobal(pos))
        else:
            menu.exec_(widget.mapToGlobal(pos))

    def _set_demo_scenario(self,name):
        self._demo_scenario=name
        self._tick()

    def _demo_value(self,pv):
        suffix = pv[len(self.base):]
        scenario={
            "Forward hard limit":{"-LimFwd":0,"-SumIlockFwd":1,".HLS":1},
            "Backward hard limit":{"-LimBwd":0,"-SumIlockBwd":1,".LLS":1},
            "Forward soft limit":{"-SftLimFwdIlock":1,"-SumIlockFwd":1,".LVIO":1},
            "Backward soft limit":{"-SftLimBwdIlock":1,"-SumIlockBwd":1,".LVIO":1},
            "Axis fault":{"-ErrId":4660,"-Blocked":1,"-MsgTxt":"Simulated axis fault",".MSTA":0x4302},
            "Home switch":{"-HomeSwitch":1},
            "Not homed":{"-Homed":0},
        }.get(self._demo_scenario,{})
        if suffix in scenario:
            return scenario[suffix]
        if suffix in self._overrides:
            return self._overrides[suffix]
        t = time.monotonic()-self._started
        actual = 10+0.01*math.sin(t)
        values = {"-PosAct":actual,"-PosSet":10,"-TgtPosCmd":10,"-PosErr":10-actual,
                  "-VelAct":0,"-TgtVelCmd":1,"-AccCmd":2,"-DecCmd":2,
                  "-TgtPosCmd.EGU":"mm","-EnaCmd":1,"-EnaCmd-RB":1,"-EnaAct":1,"-Homed":1,
                  "-CfgDLLM":-50,"-CfgDHLM":50,"-LimFwd":1,"-LimBwd":1,"-SftLimFwdEna":1,"-SftLimBwdEna":1,"-SftLimFwdEna-RB":1,"-SftLimBwdEna-RB":1,
                  "-Enc01-HmeProc":11,"-Enc01-HmeVelToCam":1,"-Enc01-HmeVelFrmCam":0.2,"-Enc01-HmeAcc":2,"-Enc01-HmeDec":2,"-Enc01-Homed":1,"-movHomCmd":14,"-AtTarget":1,"-InRT":1,"-EncCnt":2,"-SetEncIdCmd-RB":1,
                  "-MsgTxt":"","-IlockTxt":"","-Ctrl-Kp":1,"-Ctrl-Ki":0,"-Ctrl-Kd":0,
                  ".RBV":actual+5,".VAL":15,".VELO":1,".EGU":"mm",".DMOV":1,
                  ".CNEN":1,".MSTA":0x4102,".HLM":50,".LLM":-50,".TWV":0.1,"-TwkDstCmd":0.1}
        return values.get(suffix,0)

    def _monitor_scope(self):
        native=self.interface.currentData()=="native"
        core=("-PosAct","-PosSet","-TgtPosCmd","-TgtVelCmd","-VelAct","-PosErr","-TgtPosCmd.EGU","-EnaAct","-EnaCmd-RB","-Homed","-Moving","-AtTarget","-InRT","-ErrId","-WrnId","-MsgTxt","-IlockTxt","-Blocked","-SumIlockFwd","-SumIlockBwd","-LimFwd","-LimBwd","-SftLimFwdIlock","-SftLimBwdIlock","-SftLimFwdEna-RB","-SftLimBwdEna-RB","-CfgDLLM","-CfgDHLM","-HomeSwitch","-Busy") if native else (".RBV",".VAL",".VELO",".EGU",".CNEN",".DMOV",".MSTA",".LVIO",".HLS",".LLS",".LLM",".HLM")
        wanted={self.base+s for s in core}
        wanted.add(self.base+self.tweak_suffix)
        wanted.update(self.base+k for k in self._side_sources)
        wanted.update(pv for pv,w in self._labels.items() if w.isVisible())
        wanted.update(self.base+s for s,w in self._summary_values.items() if w.isVisible())
        wanted.update(self.base+s for s,w in self._controller_live.items() if w.isVisible())
        tab=self.detail_tabs.tabText(self.detail_tabs.currentIndex())
        if tab in ("Encoders","Homing"):
            wanted.update(self.base+s for s in ("-EncCnt","-SetEncIdCmd-RB","-EncMode-RB","-movHomCmd","-SeqState"))
        if tab=="Readiness":
            from ecmc_axis_readiness import diagnose
            wanted.update(self.base+k for row in diagnose({},native) for k in row[3])
        return wanted & set(self._labels)

    def _invalidate_scope(self,*_):
        self._scope_cache=None
        self._scope_deadline=0.0
        self._detail_deadline=0.0

    def _toggle_gui_timing(self,enabled):
        self._gui_timings.clear()
        self._gui_previous_tick=None
        self._gui_timing_deadline=0.0
        self.gui_timing_label.setText('Collecting GUI timing samples…' if enabled else '')
        self.gui_timing_label.setVisible(enabled)

    def _record_gui_timing(self,start,scope_end):
        end=time.perf_counter()
        gap=None if self._gui_previous_tick is None else (start-self._gui_previous_tick)*1000
        self._gui_previous_tick=start
        self._gui_timings.append(((end-start)*1000,(scope_end-start)*1000,gap))
        if end<self._gui_timing_deadline:return
        self._gui_timing_deadline=end+1.0
        rows=self._gui_timings
        gaps=[r[2] for r in rows if r[2] is not None]
        text=f'GUI tick avg/max {sum(r[0] for r in rows)/len(rows):.1f}/{max(r[0] for r in rows):.1f} ms · setup max {max(r[1] for r in rows):.1f} ms'
        if gaps:text+=f' · tick gap avg/max {sum(gaps)/len(gaps):.0f}/{max(gaps):.0f} ms'
        self.gui_timing_label.setText(text)
        self.gui_timing_label.setToolTip('Last 100 update calls. Tick time excludes deferred Qt painting; tick gap includes event-loop delays and manual refreshes. Nominal interval 200 ms.')

    def _sync_monitor_scope(self):
        now=time.monotonic()
        if self._scope_cache is not None and now<self._scope_deadline:
            return self._scope_cache
        wanted=self._monitor_scope()
        if self._auto_precision:
            wanted.update(self.base+p for p in {self._precision_suffix(n[len(self.base):]) for n in wanted} if p)
        if not self.demo:
            from ecmc_pv_subscriptions import shared_subscriptions
            for name in set(self._pvs)-wanted:
                self._pvs.pop(name).close()
            for name in wanted-set(self._pvs):
                try: self._pvs[name]=shared_subscriptions.acquire(name)
                except Exception: pass
        self._scope_cache=wanted
        self._scope_deadline=now+1.0
        return wanted

    def _start(self):
        if self._closed or not self.isVisible() or self.timer.isActive():
            return
        if self._asyn_group_target and not self._asyn_group_requested:
            self._asyn_group_requested = True
            self.asyn_group.request(*self._asyn_group_target)
        self.timer.start()
        self._tick()

    def _stop(self):
        self.timer.stop()
        self._invalidate_scope()
        self._rendered_names.clear()
        self._encoder_state_cache=None
        self._gui_previous_tick=None
        if hasattr(self,'_live_trend'):
            self._live_trend.clear()
        for pv in self._pvs.values():
            try:
                pv.disconnect()
            except Exception:
                pass
        self._pvs.clear()
        self._display_precisions.clear()
        for label in self._labels.values():
            if isinstance(label,(BooleanValue,BooleanStatus)):
                label.set_value(None)
            else:
                label.setText("—")
        if self._overview is not None:
            self._overview.set_values({})
            self._overview.set_armed(False)
            self._overview.set_pending(None)
        for label in getattr(self,"_controller_live",{}).values():
            label.setText("—")
        for label in getattr(self,"_summary_values",{}).values():
            label.setText("—")
        for icon in self._status_icons + self._msta_icons:
            icon.set_values({})
        if hasattr(self,"enable_button"): self.enable_button.set_value(None)
        if getattr(self,"home_indicators",None) is not None: self.home_indicators.update_samples({})
        if hasattr(self,'_readiness'): self._readiness.update_samples({})
        for value in getattr(self,"_side_sources",{}).values():
            value.setText("—")
        self.status.setText("Paused")
        self.alarm_summary.set_summary("unknown", "Monitoring paused")
        self._update_controls()
        self.status.setStyleSheet("")

    def _tick(self):
        started=time.perf_counter()
        if not self.isVisible():
            self._stop()
            return
        if self.demo:
            now=time.monotonic()
            dt=now-self._demo_tick_time
            self._demo_tick_time=now
            for native,model in self._demo_motion.items():
                low,high=("-CfgDLLM","-CfgDHLM") if native else (".LLM",".HLM")
                if self._demo_value(self.base+("-EnaAct" if native else ".CNEN"))!=1: model.stop()
                model.step(dt,self._demo_value(self.base+low),self._demo_value(self.base+high))
            x,m=self._demo_motion[True],self._demo_motion[False]
            self._overrides.update({"-PosAct":x.position,"-PosSet":x.position,"-VelAct":x.velocity,
                "-PosErr":0,"-Busy":int(x.active),"-Moving":int(x.active),"-AtTarget":int(not x.active),
                ".RBV":m.position,".DMOV":int(not m.active),".MSTA":0x4100 | (0x400 if m.active else 2)})
        wanted=self._sync_monitor_scope()
        scope_end=time.perf_counter()
        now=time.monotonic()
        detail_due=now>=self._detail_deadline
        if detail_due:self._detail_deadline=now+0.5
        self._display_precisions = {}
        for name in wanted:
            if not name.endswith(".PREC"):
                continue
            suffix = name[len(self.base):]
            if self.demo:
                value = 4
            else:
                lease = self._pvs.get(name)
                snap = lease.snapshot() if lease is not None else {}
                value = snap.get("value") if snap.get("connected") and snap.get("received") is not None and snap.get("severity") != 3 else None
            self._display_precisions[suffix] = value
        count = 0
        samples = {}
        active_names=wanted & self._labels.keys()
        render_names=active_names | self._rendered_names
        self._rendered_names=set(active_names)
        for name in render_names:
            label=self._labels[name]
            value = None
            if name in active_names:
                if self.demo:
                    value = self._demo_value(name)
                else:
                    lease=self._pvs.get(name)
                    if lease is not None:
                        snap=lease.snapshot()
                        if snap.get("connected") and snap.get("received") is not None and snap.get("severity")!=3:
                            value=snap.get("value")
            samples[name[len(self.base):]] = value
            count += value is not None
            if isinstance(label,(BooleanValue,BooleanStatus)):
                label.set_value(axis_status_value(name[len(self.base):],value))
            else:
                suffix = name[len(self.base):]
                text = source_label(value) if suffix in SOURCE_COMMANDS else self._format_display(suffix,value)
                color = ""
                if suffix in ("-ErrId","-WrnId"):
                    try:
                        code = int(value)
                        text = f"0x{code:X}" if code else "0"
                        color = ("#c43c3c" if suffix=="-ErrId" else "#b7791f") if code else "#26804b"
                    except (TypeError,ValueError,OverflowError):
                        pass
                elif suffix in ("-PosAct",".RBV","-VelAct"):
                    color = "#287bc0" if value is not None else ""
                elif suffix in ("-TgtPosCmd",".VAL","-TgtVelCmd",".VELO"):
                    color = "#26804b" if value is not None else ""
                style = f"color: {color};" if color else ""
                if label.styleSheet() != style:
                    label.setStyleSheet(style)
                if label.text() != text:
                    label.setText(text)
        if not self.tweak_value.hasFocus() and not self._writes and not self._tweak_dirty:
            value=samples.get(self.tweak_suffix)
            text=self._format_display(self.tweak_suffix,value) if value is not None else ""
            if self.tweak_value.text()!=text:
                self.tweak_value.setText(text)
                self.tweak_value.setCursorPosition(0)
        self.enable_button.set_value(samples.get("-EnaCmd-RB" if self.interface.currentData()=="native" else ".CNEN"))
        if detail_due and self.home_indicators is not None and self.home_indicators.isVisible(): self.home_indicators.update_samples(samples)
        if detail_due and self.home_status is not None and self.home_status.isVisible():
            proc=samples.get("-movHomCmd")
            self.home_status.setText(f"IOC procedure: {home_procedure_label(proc)} · Homed: {samples.get('-Homed')} · Busy: {samples.get('-Busy')} · Sequence state: {samples.get('-SeqState')}")
        if self._encoder_homing is not None and self._encoder_homing.isVisible():
            self._encoder_homing.set_axis_state(samples.get("-EncCnt"),samples.get("-SetEncIdCmd-RB"))
        if self._encoder_overview is not None and self._encoder_overview.isVisible():
            state=(samples.get("-EncCnt"),samples.get("-SetEncIdCmd-RB"),samples.get("-EncMode-RB"),self.arm.isChecked() and not self._writes and self._jog_native is None and not self._jog_stops and all(samples.get(k)==0 for k in ("-EnaAct","-EnaCmd-RB","-Busy","-Moving")))
            if state!=self._encoder_state_cache:
                self._encoder_state_cache=state
                self._encoder_overview.set_axis_state(*state)
        else:self._encoder_state_cache=None
        if detail_due and self._readiness.isVisible(): self._readiness.update_samples(samples)
        severity,message=axis_alarm_summary(samples, self.interface.currentData() == 'native')
        self.alarm_summary.set_summary(severity, 'No active alarms or interlocks' if severity=='ok' else message)
        self._prefill_move(samples)
        self._overview.set_values(samples)
        if self._live_trend.isVisible(): self._live_trend.append(samples)
        for suffix,label in self._controller_live.items():
            if not label.isVisible():continue
            text=self._format_display(suffix,samples.get(suffix))
            if label.text()!=text: label.setText(text)
        units=samples.get("-TgtPosCmd.EGU" if self.interface.currentData()=="native" else ".EGU")
        units=str(units).strip() if units is not None else ""
        for suffix,label in self._summary_values.items():
            caption,base_caption=self._summary_captions[suffix]
            unit=units+("/s" if suffix in ("-VelAct",".VELO") else "") if units else ""
            caption_text=base_caption+(" ["+unit+"]" if unit else "")
            if caption.text()!=caption_text:caption.setText(caption_text)
            text = self._format_display(suffix,samples.get(suffix))
            if label.text()!=text:
                label.setText(text)
        samples.update({"msta:"+label: bit for label,bit in decode_msta(samples.get(".MSTA")).items()})
        for icon in self._status_icons + self._msta_icons:
            if icon.isVisible():
                if icon.key in ("-LimFwd","-LimBwd"):
                    icon.set_values({icon.key:axis_status_value(icon.key,samples.get(icon.key))})
                else:icon.set_values(samples)
        for key,value in self._side_sources.items():
            mode=samples.get(key)
            text={0:"Int.",1:"PLC"}.get(mode,"—")
            if value.text()!=text:value.setText(text)
            style="color: #26804b;" if mode==0 else "color: #b7791f;" if mode==1 else "color: #89939e;"
            if value.styleSheet()!=style:value.setStyleSheet(style)
        expected=len(wanted & set(self._labels))
        self.status.setText(f"{'DEMO — ' if self.demo else ''}{count}/{expected} visible / essential signals")
        self.settings_button.setToolTip(self.status.text())
        status_style = "color: #26804b;" if count == expected else "color: #b7791f;" if count else "color: #c43c3c;"
        if self.status.styleSheet() != status_style:
            self.status.setStyleSheet(status_style)

        self._update_controls()
        if self.gui_timing_label.isVisible():self._record_gui_timing(started,scope_end)

    def showEvent(self,event):
        super().showEvent(event)
        QtCore.QTimer.singleShot(0,self._start)

    def hideEvent(self,event):
        self._release_jog()
        for model in self._demo_motion.values(): model.stop()
        if self._position_task is not None:
            self._position_task.cancelled.set()
        self._generation += 1
        self._stop()
        super().hideEvent(event)

    def closeEvent(self,event):
        if self._diagnosis_popup is not None:
            self._diagnosis_popup.close()
        self._release_jog()
        if self._position_task is not None:
            self._position_task.cancelled.set()
        self._closed = True
        self._stop()
        super().closeEvent(event)
