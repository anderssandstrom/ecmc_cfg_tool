"""Modeless controller tuning window, using native ECMC moves and CA monitors."""
import math
import time
from ecmc_acquisition import bounded_series, append_sample, export_event_csv
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_native_motion import NativeMotionMixin, NATIVE_PV_SUFFIXES, numeric_readback


def scan_points(a, b, steps):
    if not all(math.isfinite(v) for v in (a, b)) or a == b:
        raise ValueError('Enter two different finite endpoints')
    if not 1 <= steps <= 10000:
        raise ValueError('Steps must be 1–10000')
    return [a+(b-a)*i/steps for i in range(steps+1)]


def next_step(index, direction, count, snake):
    if direction > 0 and index < count-1:
        return index+1, 1
    if direction > 0:
        return (index-1 if snake else 0), -1
    if snake and index > 0:
        return index-1, -1
    return 1, 1


from ecmc_trend_hold import held_points


class Trend(QtWidgets.QWidget):
    def __init__(self, series):
        super().__init__()
        self.series = series
        self.samples = bounded_series((key for key, _, _ in series), 40000)
        self.history = 15
        self.frozen = None
        self.fixed_range = None
        self.include_zero = len(series) == 1
        self.axis_precision = 5
        self.show_legend = True
        self.dual_axis = False
        self.right_keys = set()
        self.auto_keys = set()
        self.auto_ranges = {}
        self.right_fixed_range = None
        self.right_include_zero = False
        self.limit = None
        self.sample_hold = False
        self.sampled_keys = set()
        self.setMinimumHeight(145)
        self._view = None
        self._paint_view = None
        self._drag = None
        self.setToolTip('Wheel: zoom; Shift: X only; Ctrl: Y only. Left drag: box zoom. Right drag: pan. Double-click: reset zoom.')

    def reset_zoom(self):
        self._view = None
        self._drag = None
        self.update()

    def _point(self, event):
        return event.position() if hasattr(event, "position") else QtCore.QPointF(event.pos())

    def wheelEvent(self, event):
        if self._paint_view is None:
            return super().wheelEvent(event)
        r, ranges = self._paint_view
        pos = self._point(event)
        if not r.contains(pos) or not event.angleDelta().y():
            return super().wheelEvent(event)
        factor = 0.8 ** (max(-6, min(6, event.angleDelta().y()/120)))
        fx = (pos.x()-r.left())/r.width()
        fy = (r.bottom()-pos.y())/r.height()
        def scale(pair, fraction):
            a,b = pair
            center = a+(b-a)*fraction
            return center+(a-center)*factor, center+(b-center)*factor
        mods = event.modifiers()
        xonly = bool(mods & QtCore.Qt.ShiftModifier)
        yonly = bool(mods & QtCore.Qt.ControlModifier)
        result = tuple(pair if (k==0 and yonly) or (k>0 and xonly) else scale(pair,fx if k==0 else fy)
                       for k,pair in enumerate(ranges))
        self._set_view(result)
        event.accept()

    def _set_view(self, ranges):
        if all(math.isfinite(a) and math.isfinite(b) and math.isfinite(b-a) and b>a and
               b-a>max(abs(a),abs(b),1e-12)*1e-14 for a,b in ranges):
            self._view = ranges
            self.update()

    def mousePressEvent(self,event):
        if self._paint_view is not None and event.button() in (QtCore.Qt.LeftButton,QtCore.Qt.RightButton):
            r,ranges = self._paint_view
            pos = self._point(event)
            if r.contains(pos):
                self._drag = (event.button(),pos,pos,r,ranges)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self._drag is None:
            return super().mouseMoveEvent(event)
        button,start,_,r,ranges = self._drag
        pos = self._point(event)
        self._drag = (button,start,pos,r,ranges)
        if button == QtCore.Qt.RightButton:
            dx = (start.x()-pos.x())/r.width()
            dy = (pos.y()-start.y())/r.height()
            self._set_view(tuple((a+(b-a)*(dx if k==0 else dy),b+(b-a)*(dx if k==0 else dy))
                                 for k,(a,b) in enumerate(ranges)))
        self.update()
        event.accept()

    def mouseReleaseEvent(self,event):
        if self._drag is None:
            return super().mouseReleaseEvent(event)
        button,start,_,r,ranges = self._drag
        self._drag = None
        pos = self._point(event)
        if button == QtCore.Qt.LeftButton:
            selection = QtCore.QRectF(start,pos).normalized().intersected(r)
            if selection.width()>=5 and selection.height()>=5:
                x0,x1 = (selection.left()-r.left())/r.width(),(selection.right()-r.left())/r.width()
                y0,y1 = (r.bottom()-selection.bottom())/r.height(),(r.bottom()-selection.top())/r.height()
                self._set_view(tuple((a+(b-a)*u,a+(b-a)*v) for (a,b),(u,v) in
                                     zip(ranges,((x0,x1),)+((y0,y1),)*(len(ranges)-1))))
        self.update()
        event.accept()

    def mouseDoubleClickEvent(self,event):
        self.reset_zoom()
        event.accept()

    def append(self, key, stamp, value):
        append_sample(self.samples[key], stamp, value, keep_gap=True)

    def freeze(self,checked):
        self.frozen = (time.monotonic(), {k:list(q) for k,q in self.samples.items()}) if checked else None
        if not checked:
            self.reset_zoom()
        self.update()

    def clear(self):
        self.reset_zoom()
        if self.frozen is not None:
            self.frozen = (self.frozen[0], {k:[] for k in self.samples})
        for q in self.samples.values():
            q.clear()
        self.update()

    def paintEvent(self,event):
        self._paint_view = None
        self.auto_ranges = {}
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.fillRect(self.rect(),QtGui.QColor('#f7f9fb'))
        margin = max(76, self.fontMetrics().horizontalAdvance('−0.' + '0' * self.axis_precision + 'e+00') + 8) if self.axis_precision > 5 else 76
        r = QtCore.QRectF(margin,24,self.width()-margin-(margin if self.dual_axis else 14),self.height()-49)
        if r.width() < 10 or r.height() < 10:
            return
        now, source = self.frozen if self.frozen is not None else (time.monotonic(),self.samples)
        reference = now
        start = now-self.history
        if self._view is not None:
            start,now = self._view[0]
        curves = {key: held_points(source.get(key, ()), start, now) if self.sample_hold and key not in self.sampled_keys
                  else [(t,v) for t,v in source.get(key, ()) if start<=t<=now]
                  for key, _, _ in self.series}
        data = {key: [(t,v) for t,v in seq if v is not None] for key,seq in curves.items()}
        values = [v for a in data.values() for _,v in a]
        p.setPen(QtGui.QColor('#465565'))
        x = margin + 2
        if self.show_legend:
            for key,title,color in self.series:
                p.setPen(QtGui.QColor(color))
                p.drawText(int(x),16,title)
                x += max(125, self.fontMetrics().horizontalAdvance(title) + 16)
        if not values and self._view is None:
            p.drawText(r,QtCore.Qt.AlignCenter,'Waiting for PV samples')
            return
        def bounds(samples, include_zero, fixed):
            if fixed is not None:
                return fixed
            if not samples:
                return (0., 1.)
            lo, hi = min(samples), max(samples)
            if include_zero:
                lo, hi = min(0, lo), max(0, hi)
            pad = (hi-lo)*.05 or max(abs(hi)*1e-6, 1e-9)
            return lo-pad, hi+pad
        auto = [key for key, _, _ in self.series if key in self.auto_keys]
        left = [v for key, seq in data.items() if key not in self.auto_keys and (not self.dual_axis or key not in self.right_keys) for _, v in seq]
        right = [v for key, seq in data.items() if key in self.right_keys and key not in self.auto_keys for _, v in seq]
        lo, hi = bounds(left, self.include_zero, self.fixed_range)
        rlo, rhi = bounds(right, self.right_include_zero, self.right_fixed_range)
        auto_ranges = [bounds([v for _,v in data[key]], False, None) for key in auto]
        if self._view is not None and len(self._view) == 3 + len(auto):
            (lo,hi),(rlo,rhi) = self._view[1:3]
            auto_ranges = list(self._view[3:])
        self.auto_ranges = dict(zip(auto, auto_ranges))
        self._paint_view = (r, ((start,now),(lo,hi),(rlo,rhi),*auto_ranges))
        for i in range(5):
            y = r.top()+r.height()*i/4
            x = r.left()+r.width()*i/4
            p.setPen(QtGui.QColor('#dce3e9'))
            p.drawLine(QtCore.QPointF(r.left(),y),QtCore.QPointF(r.right(),y))
            p.drawLine(QtCore.QPointF(x,r.top()),QtCore.QPointF(x,r.bottom()))
            p.setPen(QtGui.QColor('#465565'))
            if not auto or any(key not in self.auto_keys and (not self.dual_axis or key not in self.right_keys) for key,_,_ in self.series):
                p.drawText(QtCore.QRectF(0,y-9,margin-6,18),QtCore.Qt.AlignRight|QtCore.Qt.AlignVCenter,f'{hi-(hi-lo)*i/4:.{self.axis_precision}g}')
            if self.dual_axis:
                p.drawText(QtCore.QRectF(r.right()+6,y-9,margin-8,18),QtCore.Qt.AlignLeft|QtCore.Qt.AlignVCenter,f'{rhi-(rhi-rlo)*i/4:.{self.axis_precision}g}')
            p.drawText(QtCore.QRectF(x-28,r.bottom()+3,56,18),QtCore.Qt.AlignCenter,f'{start-reference+(now-start)*i/4:.4g}s')
        p.save()
        p.setClipRect(r)
        if self.limit is not None:
            p.setPen(QtGui.QPen(QtGui.QColor('#c43b3b'),1.2,QtCore.Qt.DashLine))
            for v in (-self.limit,self.limit):
                if lo<=v<=hi:
                    y=r.bottom()-(v-lo)/(hi-lo)*r.height()
                    p.drawLine(QtCore.QPointF(r.left(),y),QtCore.QPointF(r.right(),y))
        for key,_,color in self.series:
            low, high = self.auto_ranges.get(key, (rlo, rhi) if self.dual_axis and key in self.right_keys else (lo, hi))
            path = QtGui.QPainterPath()
            started = False
            points=curves[key]
            if len(points)>max(1000,int(r.width())*4):
                from ecmc_trend_hold import envelope_points
                points=envelope_points(points,start,now,max(1,int(r.width())))
            for stamp,v in points:
                if v is None:
                    started=False
                    continue
                if stamp<start or stamp>now:
                    continue
                x=r.left()+(stamp-start)/(now-start)*r.width()
                y=r.bottom()-(v-low)/(high-low)*r.height()
                if started:
                    path.lineTo(x,y)
                else:
                    path.moveTo(x,y)
                    started=True
            p.setPen(QtGui.QPen(QtGui.QColor(color),1.5))
            p.drawPath(path)
        p.restore()
        if self._drag is not None and self._drag[0] == QtCore.Qt.LeftButton:
            _,a,b,_,_ = self._drag
            p.setPen(QtGui.QPen(QtGui.QColor('#287bc0'),1,QtCore.Qt.DashLine))
            p.drawRect(QtCore.QRectF(a,b).normalized().intersected(r))


class TuningWindow(NativeMotionMixin,QtWidgets.QDialog):
    sample = QtCore.Signal(str,float,object,int) if hasattr(QtCore,'Signal') else QtCore.pyqtSignal(str,float,object,int)

    def __init__(self,parent,client,base,demo=False,read_config=None,read_lag=None,read_jerk=None,write_jerk=None,read_auto_enable=None,writes_allowed=None, compact=False):
        super().__init__(parent)
        self.setWindowTitle('Controller tuning — '+base+(' [DEMO]' if demo else ''))
        self.setModal(False)
        self.compact=compact
        if compact:
            self.setWindowTitle('Motion — '+base+(' [DEMO]' if demo else ''))
            self.setWindowFlags(QtCore.Qt.Tool | QtCore.Qt.WindowCloseButtonHint)
        else:
            self.resize(800,570)
        self.client,self.base,self.demo=client,base,demo
        self.read_config=read_config
        self.read_lag=read_lag
        self.read_jerk=read_jerk
        self.write_jerk=write_jerk
        self.read_auto_enable=read_auto_enable
        self.writes_allowed=writes_allowed or (lambda: True)
        self.auto_enable_timeout=0.0
        self.scan_failure=''
        self.traj_type=None
        self.paused=False
        self.pause_requested=False
        self.stats_count=0
        self.stats_sum_sq=0.
        self.stats_min=None
        self.stats_max=None
        self.stats_start=time.monotonic()
        self.stop_confirm_after=0.
        self.stop_sent=False
        self.killing=False
        self.sim_enabled=1
        self.sim_auto=1
        self.scan_mode=None
        self.bounds=None
        self.busy_seen_at=0.
        self.active=False
        self.stop_pending=False
        self.pvs={}
        self._daq_windows=[]
        self.latest={}
        self._monitor_generation=0
        self._monitor_running=False
        self.points=[]
        self.sim_pos=0.
        self.sim_target=0.
        self.last_tick=time.monotonic()
        self.sample.connect(self._queued_sample)
        layout=QtWidgets.QVBoxLayout(self)
        controls=QtWidgets.QGridLayout()
        self.inputs={}
        self.tweak_pending=False
        self.tweak_deadline=0.
        if compact:
            layout.setContentsMargins(5,5,5,5)
            layout.setSpacing(3)
            controls.setSpacing(3)
        for i,(key,title,default) in enumerate((
            ('a','A',''),('b','B',''),('steps','Steps','1'),
            ('dwell','Dwell [s]','0' if compact else '0.2'),('velo','Velocity',''),('acc','Acc [EGU/s²]',''),('dec','Dec [EGU/s²]',''))):
            edit=QtWidgets.QLineEdit(default)
            self.inputs[key]=edit
            if key in ('a', 'b'):
                edit.setPlaceholderText('Required')
            if not compact:
                controls.addWidget(QtWidgets.QLabel(title),0,i)
                controls.addWidget(edit,1,i)
        self.relative=QtWidgets.QCheckBox('Relative')
        self.relative.setChecked(not compact)
        self.snake=QtWidgets.QCheckBox('Snake')
        self.snake.setChecked(True)
        self.start_btn=QtWidgets.QPushButton('Start scan')
        self.stop_btn=QtWidgets.QPushButton('STOP')
        self.stop_btn.setStyleSheet('font-weight:bold;color:white;background:#a52e2e')
        self.start_btn.clicked.connect(self.start_scan)
        self.stop_btn.clicked.connect(self.stop_scan)
        self.kill_btn=QtWidgets.QPushButton('KILL')
        self.kill_btn.setStyleSheet('font-weight:bold;color:white;background:#711414')
        self.kill_btn.setToolTip('Cancel scan and disable drive. Not a safety-rated emergency stop.')
        self.kill_btn.clicked.connect(self.kill_scan)
        self.mode_label=QtWidgets.QLabel('Mode: unknown')
        if not compact:
            for i,w in enumerate((self.relative,self.snake,self.start_btn,self.stop_btn,self.kill_btn)):
                controls.addWidget(w,2,i)
            controls.addWidget(self.mode_label,2,5,1,2)
        self.pause_btn=QtWidgets.QPushButton('Pause')
        self.pause_btn.setEnabled(False)
        self.pause_btn.clicked.connect(self.toggle_pause)
        if not compact:
            controls.addWidget(self.pause_btn,3,2)
        self.enable_btn=QtWidgets.QPushButton('Enable drive')
        self.enable_btn.clicked.connect(self.enable_drive)
        if not compact:
            controls.addWidget(self.enable_btn,3,3,1,2)
        self.jerk_label=QtWidgets.QLabel('Jerk [EGU/s³]')
        self.jerk_edit=QtWidgets.QLineEdit('')
        self.jerk_edit.setEnabled(False)
        self.jerk_edit.setToolTip('Ruckig only. Applied before scan start through Cfg.SetAxisJerk; blank retains the IOC setting.')
        if not compact:
            controls.addWidget(self.jerk_label,3,5)
            controls.addWidget(self.jerk_edit,3,6)
        if compact:
            # Retain all scan parameters; less frequently changed values expand on demand.
            for i,(key,title) in enumerate((('a','A'),('b','B'),('steps','Steps'),('velo','Vel'),('dwell','Dwell [s]'))):
                self.inputs[key].setMaximumWidth(58)
                controls.addWidget(QtWidgets.QLabel(title),2,i)
                controls.addWidget(self.inputs[key],3,i)
            self.tweak_edit=QtWidgets.QLineEdit('')
            self.tweak_edit.setPlaceholderText('Distance')
            self.tweak_edit.setFixedWidth(66)
            self.tweak_minus=QtWidgets.QToolButton()
            self.tweak_minus.setArrowType(QtCore.Qt.LeftArrow)
            self.tweak_minus.setToolTip('Tweak backward')
            self.tweak_plus=QtWidgets.QToolButton()
            self.tweak_plus.setArrowType(QtCore.Qt.RightArrow)
            self.tweak_plus.setToolTip('Tweak forward')
            self.tweak_minus.clicked.connect(lambda: self.tweak_move(-1))
            self.tweak_plus.clicked.connect(lambda: self.tweak_move(1))
            self.actual_label=QtWidgets.QLabel('—')
            self.actual_label.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.FixedFont))
            self.actual_label.setAlignment(QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            # Reserve space for the longest six-significant-digit scientific notation.
            # Readback changes must not resize the tweak controls.
            metrics=self.actual_label.fontMetrics()
            self.actual_label.setFixedWidth(metrics.horizontalAdvance('-0.000999999')+8)
            top=QtWidgets.QHBoxLayout()
            for button in (self.tweak_minus,self.tweak_plus):
                button.setFixedSize(30, 26)
                button.setAutoRaise(False)
                button.setEnabled(False)
            self.tweak_edit.setEnabled(False)
            self.actual_label.setToolTip('Actual position in axis engineering units')
            for w in (QtWidgets.QLabel('Tweak'),self.tweak_edit,self.tweak_minus,self.tweak_plus,self.actual_label,self.enable_btn):
                top.addWidget(w)
            layout.addLayout(top)
            self.enable_btn.setText('Enable')
            self.start_btn.setText('Start')
            options=QtWidgets.QHBoxLayout()
            options.addWidget(self.relative)
            options.addWidget(self.snake)
            self.more=QtWidgets.QToolButton()
            self.more.setText('Acc/Dec…')
            self.more.setCheckable(True)
            options.addWidget(self.more)
            options.addStretch()
            controls.addLayout(options,4,0,1,5)
            advanced=QtWidgets.QWidget()
            adv=QtWidgets.QGridLayout(advanced)
            adv.setContentsMargins(0,0,0,0)
            for i,(title,edit) in enumerate((('Acc',self.inputs['acc']),('Dec',self.inputs['dec']),('Jerk',self.jerk_edit))):
                adv.addWidget(QtWidgets.QLabel(title),0,i)
                adv.addWidget(edit,1,i)
            advanced.hide()
            self.more.toggled.connect(advanced.setVisible)
            self.more.toggled.connect(lambda _: self.adjustSize())
            controls.addWidget(advanced,5,0,1,5)
            row=QtWidgets.QHBoxLayout()
            for w in (self.start_btn,self.pause_btn,self.stop_btn,self.kill_btn):
                row.addWidget(w)
            controls.addLayout(row,6,0,1,5)
            self.mode_label.hide()
            self.jerk_label.hide()
        layout.addLayout(controls)
        self.status=QtWidgets.QLabel('Idle' if compact else 'Idle — enter scan endpoints explicitly')
        self.status.setWordWrap(True)
        if compact:
            self.status.setMaximumWidth(320)
        layout.addWidget(self.status)
        if compact:
            self.position=self.error=None
            self.readouts={}
            self.stats_label=self.lag_label=None
        else:
            self.position=Trend([('PosSet','PosSet','#287bc0'),('PosAct','PosAct','#d06d22')])
            self.error=Trend([('PosErr','PosErr','#a64070')])
            layout.addWidget(self.position,1)
            layout.addWidget(self.error,1)
            stats=QtWidgets.QHBoxLayout()
            self.stats_label=QtWidgets.QLabel('RMS: —    Peak: —    P–P: —')
            stats.addWidget(self.stats_label,1)
            self.lag_label=QtWidgets.QLabel('Lag: unknown')
            stats.addWidget(self.lag_label)
            reset=QtWidgets.QPushButton('Reset stats')
            reset.clicked.connect(self.reset_stats)
            stats.addWidget(reset)
            layout.addLayout(stats)
            row=QtWidgets.QHBoxLayout()
            row.addWidget(QtWidgets.QLabel('History [s]'))
            history=QtWidgets.QSpinBox()
            history.setRange(2,120)
            history.setValue(15)
            history.valueChanged.connect(self._history)
            row.addWidget(history)
            clear=QtWidgets.QPushButton('Clear plots')
            clear.clicked.connect(self.position.clear)
            clear.clicked.connect(self.error.clear)
            row.addWidget(clear)
            freeze=QtWidgets.QCheckBox('Freeze')
            freeze.toggled.connect(self.position.freeze)
            freeze.toggled.connect(self.error.freeze)
            row.addWidget(freeze)
            fixed=QtWidgets.QCheckBox('Fixed ±error')
            self.error_range=QtWidgets.QLineEdit('0.01')
            self.error_range.setMaximumWidth(74)
            self.error_range.setEnabled(False)
            def scale():
                self.error_range.setEnabled(fixed.isChecked())
                try:
                    v=float(self.error_range.text())
                    if not math.isfinite(v) or v<=0: raise ValueError()
                    self.error.fixed_range=(-v,v) if fixed.isChecked() else None
                    self.error_range.setStyleSheet('')
                except ValueError:
                    self.error_range.setStyleSheet('background:#ffd7d7')
                    if not fixed.isChecked(): self.error.fixed_range=None
            fixed.toggled.connect(scale)
            self.error_range.editingFinished.connect(scale)
            row.addWidget(fixed)
            row.addWidget(self.error_range)
            export=QtWidgets.QPushButton('Export CSV')
            export.clicked.connect(self.export_csv)
            row.addWidget(export)
            analyze=QtWidgets.QPushButton('Analyze in DAQ')
            analyze.setToolTip('Open buffered position and following-error samples; no new acquisition or motion commands.')
            analyze.clicked.connect(self.open_daq)
            row.addWidget(analyze)
            layout.addLayout(row)
            readouts=QtWidgets.QGridLayout()
            self.readouts={}
            for column,(key,title) in enumerate((
                    ('PosAct','Actual position'), ('Target','Target command'),
                    ('PosSet','Trajectory setpoint'), ('PosErr','Position error'),
                    ('Enabled','Drive state'), ('EnableCmd','Enable request'))):
                readouts.addWidget(QtWidgets.QLabel(title),0,column)
                label=QtWidgets.QLabel('—')
                readouts.addWidget(label,1,column)
                self.readouts[key]=label
            layout.addLayout(readouts)
        self.timer=QtCore.QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        if demo:
            if not compact:
                self.inputs['a'].setText('-1')
                self.inputs['b'].setText('1')
            self.inputs['velo'].setText('1')
            self.inputs['acc'].setText('5')
            self.inputs['dec'].setText('5')
            self.traj_type=1
            self.jerk_edit.setText('50')
            self.jerk_edit.setEnabled(True)
        if compact:
            if demo:
                self.tweak_edit.setText('0.1')
                self._initialize_compact_scan()
            self.resize(self.sizeHint())
        # Passive monitors start when the dialog becomes visible.

    def _initialize_compact_scan(self):
        # Populate only empty endpoints; never overwrite the operator's settings.
        if not self.compact or self.active or self.stop_pending or self.tweak_pending:
            return
        if self.relative.isChecked() or any(self.inputs[key].text().strip() for key in ('a','b')):
            return
        # Prefer the current setpoint over a potentially staged target command.
        a=self._value('PosSet')
        if a is None:
            a=self._value('Target')
        try:
            tweak=float(self.tweak_edit.text())
            if a is None or not all(math.isfinite(x) for x in (a,tweak,a+tweak)) or tweak==0 or a+tweak==a:
                return
        except (ValueError,TypeError):
            return
        self.inputs['a'].setText(format(a,'.15g'))
        self.inputs['b'].setText(format(a+tweak,'.15g'))

    def _history(self,value):
        self.position.history=self.error.history=value

    def _connect(self):
        if self.demo or self._monitor_running:
            return
        ep=getattr(self.client,'_epics',None)
        if ep is None:
            self.status.setText('Tuning popup requires pyepics for CA monitors')
            self.start_btn.setEnabled(False)
            return
        self._monitor_generation+=1
        generation=self._monitor_generation
        self._monitor_running=True
        # Keep all graph samples, not just the most recent value at repaint.
        suffixes=dict(NATIVE_PV_SUFFIXES)
        if self.compact:
            suffixes['Tweak']='TwkDstCmd'
        for key,suffix in suffixes.items():
            def cb(pvname=None,value=None,severity=None,_key=key,**kw):
                self.sample.emit(_key,time.monotonic(),numeric_readback(value,severity),generation)
            try:
                self.pvs[key]=ep.PV(self.base+'-'+suffix,auto_monitor=True,callback=cb)
            except Exception:
                pass

    def _queued_sample(self,key,stamp,value,generation):
        if self._monitor_running and generation==self._monitor_generation:
            self._sample(key,stamp,value)

    def _pause_idle_monitoring(self):
        if self.active or self.stop_pending or self.tweak_pending:
            return
        self.timer.stop()
        self._monitor_generation+=1
        self._monitor_running=False
        for pv in self.pvs.values():
            try:
                pv.clear_callbacks()
                pv.disconnect()
            except Exception:
                pass
        self.pvs.clear()
        self.latest.clear()
        self.start_btn.setEnabled(False)
        self.enable_btn.setEnabled(False)
        self.status.setText('Monitoring paused')
        now=time.monotonic()
        for trend in (self.position,self.error):
            if trend is None:
                continue
            for key in trend.samples:
                trend.append(key,now,None)

    def showEvent(self,event):
        super().showEvent(event)
        if not self.timer.isActive():
            self.last_tick=time.monotonic()
            self._connect()
            self.timer.start()
            if not self.active and not self.stop_pending:
                self.start_btn.setEnabled(self.demo or bool(self.pvs))
                self.status.setText('Ready' if self.demo else 'Waiting for native readbacks')

    def hideEvent(self,event):
        self._pause_idle_monitoring()
        super().hideEvent(event)

    def _sample(self,key,stamp,value):
        self.latest[key]=value
        if key=='TrajType':
            previous=self.traj_type
            self.traj_type=int(value) if value in (0,1) else None
            if self.traj_type!=previous and not self.active:
                self.jerk_edit.clear()
                self.jerk_edit.setEnabled(self.traj_type==1 and not self.stop_pending)
                if self.traj_type==1 and self.read_jerk is not None:
                    # Defer the one-time command read; do not poll the command interface.
                    QtCore.QTimer.singleShot(0,self._load_jerk)
        if key=='Stat' and value is not None and int(value)&(1<<3):
            self.busy_seen_at=stamp
        if self.compact and key=='Tweak' and value is not None and not self.tweak_edit.text().strip():
            self.tweak_edit.setText(f'{value:g}')
        if self.compact and key in ('PosSet','Target','Tweak'):
            self._initialize_compact_scan()
        if self.position is not None and key in self.position.samples:
            self.position.append(key,stamp,value)
        if self.error is not None and key in self.error.samples:
            self.error.append(key,stamp,value)
            if value is not None and stamp>=self.stats_start:
                self.stats_count+=1
                self.stats_sum_sq+=value*value
                self.stats_min=value if self.stats_min is None else min(value,self.stats_min)
                self.stats_max=value if self.stats_max is None else max(value,self.stats_max)
        if key in ('VELO','ACC','DEC') and value is not None:
            edit=self.inputs[key.lower()]
            if not edit.text().strip():
                edit.setText(f'{value:g}')

    def _load_jerk(self):
        if self.active or self.stop_pending or self.traj_type!=1 or self.jerk_edit.text().strip():
            return
        try:
            value=self.read_jerk()
            if math.isfinite(value) and value>0:
                self.jerk_edit.setText(f'{value:.12g}')
        except Exception as ex:
            self.jerk_edit.setToolTip(f'Jerk read unavailable: {ex}. Blank keeps current setting.')

    def _value(self,key):
        if self.demo:
            busy=int(abs(self.sim_target-self.sim_pos)>1e-9)
            stat=(self.sim_enabled<<1)|(busy<<3)|(int(not busy)<<4)|(1<<6)|(1<<7)|(1<<10)|(self.sim_auto<<24)
            return {'Stat':stat,'Auto':self.sim_auto,'PosAct':self.latest.get('PosAct',self.sim_pos),
                    'PosSet':self.sim_pos,'PosErr':self.latest.get('PosErr'),
                    'Enabled':self.sim_enabled,'EnableCmd':self.sim_enabled,
                    'ErrId':0,'Command':3,'CmdData':0,'Target':self.sim_target}.get(key)
        pv=self.pvs.get(key)
        if pv is None or not pv.connected:
            return None
        return self.latest.get(key)

    def _put(self,field,value):
        if self.demo:
            if field=='TgtPosCmd':
                self.sim_staged=value
                if self.sim_auto:
                    self.sim_target=value
            elif field=='ExeCmd':
                self.sim_target=self.sim_staged
            elif field=='StpCmd':
                self.sim_target=self.sim_pos
            elif field=='EnaCmd':
                self.sim_enabled=int(value)
                if value==0:
                    self.sim_target=self.sim_pos
            return
        self._scan_stage=f'Write {self.base}-{field} = {value:g}'
        print(f'Tuning: {self._scan_stage}', flush=True)
        return super()._put(field,value)

    def _scan_limits(self):
        if self.demo:
            return -100.,100.,10.
        if self.read_config is None:
            raise RuntimeError('Native axis limit configuration unavailable')
        c=self.read_config()
        from ecmc_axis_diagnostics import native_soft_bounds
        lo,hi=native_soft_bounds(c.get('lo'),c.get('hi'),
                                 c.get('lo_enabled'),c.get('hi_enabled'))
        vmax=c.get('vmax') if c.get('vmax_enabled')==1 else None
        return lo,hi,vmax

    def start_scan(self):
        if not self.writes_allowed():
            self.status.setText("Write protection enabled")
            return
        if self.active or self.stop_pending or self.tweak_pending:
            return
        self.scan_failure=''
        self._scan_stage='Read auto-enable configuration'
        try:
            self.auto_enable_timeout=0.0
            if self.read_auto_enable is not None and not self.demo:
                timeout=float(self.read_auto_enable())
                if math.isfinite(timeout) and timeout>0:
                    self.auto_enable_timeout=timeout
            self._scan_stage='Check native axis readiness'
            if not self.demo:
                for key in ('ErrId','Enabled','EnableCmd','Stat','Auto','PosAct'):
                    pv=self.pvs.get(key)
                    if pv is not None and pv.connected:
                        self.latest[key]=numeric_readback(pv.get(use_monitor=False, timeout=0.7), pv.severity)
            if self.auto_enable_timeout <= 0 and self._value('ErrId') == 0 and self._needs_enable():
                self.enable_btn.setFocus()
                raise RuntimeError('Use Enable drive in this window, then start the scan once the drive is enabled')
            self._ready()
            if self._bit(3)!=0 or self._bit(5)!=0:
                raise RuntimeError('Axis must be stationary before starting')
            self._scan_stage='Validate scan inputs'
            self._initialize_compact_scan()
            values = {}
            for key, label in (('a', 'Endpoint A'), ('b', 'Endpoint B'),
                               ('dwell', 'Dwell'), ('velo', 'Velocity'),
                               ('acc', 'Acceleration'), ('dec', 'Deceleration'),
                               ('steps', 'Steps')):
                edit = self.inputs[key]
                raw = edit.text().strip()
                try:
                    if not raw:
                        raise ValueError(f'{label}: enter a value')
                    try:
                        value = int(raw) if key == 'steps' else float(raw)
                    except ValueError:
                        raise ValueError(f'{label}: enter a valid number' if key != 'steps'
                                         else 'Steps: enter an integer') from None
                    if not math.isfinite(value):
                        raise ValueError(f'{label}: enter a finite value')
                    if key in ('velo', 'acc', 'dec') and value <= 0:
                        raise ValueError(f'{label}: must be positive')
                    if key == 'dwell' and value < 0:
                        raise ValueError('Dwell: must not be negative')
                    if key == 'steps' and not 1 <= value <= 10000:
                        raise ValueError('Steps: must be 1–10000')
                except ValueError:
                    edit.setFocus()
                    edit.selectAll()
                    raise
                values[key] = value
            a,b,dwell,velo,acc,dec=(values[k] for k in ('a','b','dwell','velo','acc','dec'))
            steps=values['steps']
            jerk=None
            if self.traj_type==1 and self.jerk_edit.text().strip():
                try:
                    jerk=float(self.jerk_edit.text())
                except ValueError:
                    self.jerk_edit.setFocus()
                    self.jerk_edit.selectAll()
                    raise ValueError('Jerk: enter a valid number or leave blank') from None
                if not math.isfinite(jerk) or jerk<=0:
                    raise ValueError('Ruckig jerk must be finite and positive')
                if not self.demo and self.write_jerk is None:
                    raise RuntimeError('Jerk configuration unavailable')
            if self.relative.isChecked():
                actual=self._value('PosAct')
                a,b=a+actual,b+actual
            points=scan_points(a,b,steps)
            self._scan_stage='Read native scan limits'
            lo,hi,vmax=self._scan_limits()
            if min(a,b)<lo or max(a,b)>hi:
                raise RuntimeError('Scan outside native ECMC soft limits')
            if vmax is not None and (vmax<=0 or velo>vmax):
                raise RuntimeError('Velocity exceeds native monitoring limit')
            mode=self._mode()
            self._scan_stage='Confirm motion'
            if not self.demo:
                answer=QtWidgets.QMessageBox.question(self,'Confirm repetitive native motion',
                    f'{self.base}: repeat {a:g} ↔ {b:g} in native coordinates at velocity={velo:g}, acc={acc:g}, dec={dec:g}?\\nSTOP cancels motion; KILL disables drive. Motion parameters remain changed.',
                    QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,QtWidgets.QMessageBox.No)
                if answer!=QtWidgets.QMessageBox.Yes:
                    return
                self._ready()
                if self._bit(3)!=0 or self._bit(5)!=0 or self._mode()!=mode:
                    raise RuntimeError('Axis state or execute mode changed')
            self.points,self.index,self.direction=points,0,1
            self.dwell,self.velo,self.acc,self.dec,self.use_snake=dwell,velo,acc,dec,self.snake.isChecked()
            self.scan_mode=mode
            self.bounds=(lo,hi)
            self._put('TgtVelCmd',velo)
            self._put('AccCmd',acc)
            self._put('DecCmd',dec)
            if jerk is not None:
                if self.traj_type!=1:
                    raise RuntimeError('Trajectory type changed')
                if not self.demo:
                    self.write_jerk(jerk)
            self.active=True
            self.jerk_edit.setEnabled(False)
            self.paused=False
            self.pause_requested=False
            self.pause_btn.setEnabled(True)
            self.pause_btn.setText('Pause')
            self.start_btn.setEnabled(False)
            for w in [*self.inputs.values(),self.relative,self.snake]:
                w.setEnabled(False)
            self._move()
        except Exception as ex:
            stage=self._scan_stage
            if self.active:
                self.stop_scan()
            self.scan_failure=f'{stage}: {ex}'
            self.status.setText(self.scan_failure)
            print(f'Tuning: {self.scan_failure}; Stat={self._value("Stat")}, Auto={self._value("Auto")}, EnaAct={self._value("Enabled")}, EnaCmd-RB={self._value("EnableCmd")}, auto-enable timeout={self.auto_enable_timeout:g}', flush=True)

    def tweak_move(self,direction):
        """Single relative move with the same native readiness and limits as scans."""
        if not self.writes_allowed() or self.active or self.stop_pending or self.tweak_pending:
            return
        try:
            distance=float(self.tweak_edit.text())
            if not math.isfinite(distance) or distance<=0 or direction not in (-1,1):
                raise ValueError('Enter a positive tweak distance')
            self.auto_enable_timeout=0.
            if self.read_auto_enable is not None and not self.demo:
                timeout=float(self.read_auto_enable())
                if math.isfinite(timeout) and timeout>0:
                    self.auto_enable_timeout=timeout
            if not self.demo:
                for key in ('ErrId','Enabled','EnableCmd','Stat','Auto','PosAct','VELO','ACC','DEC'):
                    pv=self.pvs.get(key)
                    self.latest[key]=numeric_readback(pv.get(use_monitor=False,timeout=0.7),pv.severity) if pv is not None and pv.connected else None
            self._ready()
            actual=self._value('PosAct')
            lo,hi,vmax=self._scan_limits()
            target=actual+direction*distance
            mode=self._mode()
            velo=1. if self.demo else self._value('VELO')
            acc=1. if self.demo else self._value('ACC')
            dec=1. if self.demo else self._value('DEC')
            if any(v is None or v<=0 for v in (velo,acc,dec)) or (vmax is not None and velo>vmax):
                raise RuntimeError('Invalid native motion parameters')
            if not self.writes_allowed():
                raise RuntimeError('Write protection enabled')
            self.tweak_sent=time.monotonic()
            self.tweak_deadline=self.tweak_sent+max(10,4*distance/velo+4*velo/min(acc,dec))+self.auto_enable_timeout
            self.tweak_target=target
            self.tweak_pending=True
            self.start_btn.setEnabled(False)
            self.native_move_absolute(target,mode,(lo,hi))
            self.status.setText(f'Tweak → {target:g}')
        except Exception as ex:
            if self.tweak_pending:
                self.stop_scan()
            self.status.setText(str(ex))

    def _move(self):
        if not self.writes_allowed():
            raise RuntimeError("Write protection enabled")
        self._ready()
        if self._mode()!=self.scan_mode or self._bit(3)!=0 or self._bit(5)!=0:
            raise RuntimeError('Axis busy or execute mode changed')
        self.sent=time.monotonic()
        self.start_pos=self._value('PosAct')
        self.idle_until=None
        self.target=self.points[self.index]
        self.native_move_absolute(self.target,self.scan_mode,self.bounds)
        self.status.setText(f'Step {self.index+1}/{len(self.points)} → {self.target:g}')

    def stop_scan(self):
        self.tweak_pending=False
        self.active=False
        self.paused=self.pause_requested=False
        self.pause_btn.setEnabled(False)
        self.pause_btn.setText('Pause')
        self.stop_pending=True
        self.killing=False
        self.stop_sent=False
        self.stop_confirm_after=time.monotonic()+0.25
        try:
            self._put('StpCmd',1)
            self.stop_sent=True
            self.status.setText('STOP requested — waiting for stationary axis')
        except Exception as ex:
            self.status.setText(f'STOP failed: {ex}. Retry or use local controls.')

    def kill_scan(self):
        self.tweak_pending=False
        self.active=False
        self.paused=self.pause_requested=False
        self.pause_btn.setEnabled(False)
        self.pause_btn.setText('Pause')
        self.stop_pending=True
        self.killing=True
        self.stop_sent=False
        self.stop_confirm_after=time.monotonic()+0.25
        errors=self.native_kill()
        self.stop_sent=not errors
        self.status.setText('KILL requested — waiting for disable readback' if not errors else
                            'KILL write failure: '+'; '.join(errors)+' — verify drive locally')

    def reset_stats(self):
        self.stats_count=0
        self.stats_sum_sq=0.
        self.stats_min=self.stats_max=None
        self.stats_start=time.monotonic()

    def open_daq(self):
        from ecmc_acquisition import sanitize_samples
        from ecmc_daq_qt import DaqWindow
        series={}
        for trend in (self.position,self.error):
            source=trend.frozen[1] if trend.frozen is not None else trend.samples
            for key,points in source.items():
                clean=sanitize_samples(points)
                if clean:
                    series[self.base+'-'+key]=clean
        if not series:
            self.status.setText('No buffered samples to analyze')
            return
        origin=min(points[0][0] for points in series.values())
        window=DaqWindow()
        window._apply_session_payload({
            'version':1,'pvs':list(series),'samples_by_pv':series,
            'capture_start_ts':origin,'analysis':{'range_auto':True}
        })
        window.setWindowTitle('Tuning capture — '+self.base+(' [DEMO]' if self.demo else ''))
        window.setAttribute(QtCore.Qt.WA_DeleteOnClose,True)
        self._daq_windows.append(window)
        window.destroyed.connect(lambda *_: self._daq_windows.remove(window) if window in self._daq_windows else None)
        window.show()

    def export_csv(self):
        path,_=QtWidgets.QFileDialog.getSaveFileName(self,'Export buffered PV samples','tuning.csv','CSV (*.csv)')
        if not path:
            return
        try:
            # Independent CA streams: no fabricated synchronized samples.
            series = {key: samples for trend in (self.position, self.error)
                      for key, samples in trend.samples.items()}
            count = export_event_csv(path, series, pv_name=lambda key: self.base+'-'+key)
            self.status.setText(f'Exported {count} buffered samples')
        except Exception as ex:
            self.status.setText(f'Export failed: {ex}')

    def toggle_pause(self):
        if not self.active or self.stop_pending:
            return
        if self.paused or self.pause_requested:
            self.paused=self.pause_requested=False
            self.pause_btn.setText('Pause')
            self.status.setText('Scan resumed')
        else:
            self.pause_requested=True
            self.pause_btn.setText('Resume')
            self.status.setText('Pause requested — finish current move')

    def _needs_enable(self):
        return self._value('Enabled') == 0 or self._value('EnableCmd') == 0

    def _can_enable(self):
        return (self._value('ErrId') == 0 and self._bit(10) == 1 and
                all(self._bit(bit) == 0 for bit in (3, 5, 11, 16, 23)))

    def enable_drive(self):
        if not self.writes_allowed():
            self.status.setText("Write protection enabled")
            return
        if self.active or self.stop_pending or self.tweak_pending:
            return
        if not self._can_enable():
            self.status.setText('Cannot enable: axis error, busy, blocked or unavailable')
            return
        if not self.demo and QtWidgets.QMessageBox.question(self,'Enable drive',f'Enable {self.base}?',QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,QtWidgets.QMessageBox.No)!=QtWidgets.QMessageBox.Yes:
            return
        if not self._can_enable():
            self.status.setText('Enable cancelled — axis state changed')
            return
        try:
            self._put('EnaCmd',1)
            self.status.setText('Enable requested — see drive readback')
        except Exception as ex:
            self.status.setText(f'Enable failed: {ex}')

    def _unlock(self):
        self.jerk_edit.setEnabled(self.traj_type==1)
        for w in [*self.inputs.values(),self.relative,self.snake]:
            w.setEnabled(True)
        self.start_btn.setEnabled(True)

    def _tick(self):
        if not self.isVisible() and not self.active and not self.stop_pending and not self.tweak_pending:
            self._pause_idle_monitoring()
            return
        now=time.monotonic()
        mode=self._mode()
        self.mode_label.setText('Mode: '+('auto execute' if mode==1 else 'execute required' if mode==0 else 'unavailable — native scan disabled'))
        if self.demo:
            diff=self.sim_target-self.sim_pos
            step=min(abs(diff),max(0,now-self.last_tick)*getattr(self,'velo',1.))
            self.sim_pos+=math.copysign(step,diff) if diff else 0
            err=0.003*math.sin(now*12) if self.active else 0.
            for key,v in (('PosSet',self.sim_pos),('PosAct',self.sim_pos-err),('PosErr',err)):
                self._sample(key,now,v)
        self.last_tick=now
        if not self.compact:
            if self.stats_count:
                rms=math.sqrt(self.stats_sum_sq/self.stats_count)
                peak=max(abs(self.stats_min),abs(self.stats_max))
                self.stats_label.setText(f'RMS: {rms:.5g}    Peak: {peak:.5g}    P–P: {self.stats_max-self.stats_min:.5g}    N: {self.stats_count}')
            else:
                self.stats_label.setText('RMS: —    Peak: —    P–P: —')
            lag=self.read_lag() if self.read_lag is not None else (0.01 if self.demo else None)
            self.error.limit=lag
            self.lag_label.setText('Lag: '+(f'±{lag:g}' if lag is not None else 'off / unknown'))
        if (self.active or self.tweak_pending) and not self.writes_allowed():
            self.stop_scan()
        self.enable_btn.setEnabled(self.writes_allowed() and not self.active and not self.stop_pending and not self.tweak_pending and self._needs_enable())
        if not self.active and not self.stop_pending and not self.tweak_pending:
            self.start_btn.setEnabled(self.writes_allowed() and mode is not None)
            self.start_btn.setToolTip('' if mode is not None else 'Native execute mode unavailable; use the motor record interface on older IOCs.')
        if self.compact:
            value=self._value('PosAct')
            self.actual_label.setText('—' if value is None else f'{value:.6g}')
            allowed=self.writes_allowed() and not (self.active or self.stop_pending or self.tweak_pending) and mode is not None and self._bit(3)==0 and self._bit(5)==0
            for w in (self.tweak_minus,self.tweak_plus,self.tweak_edit):
                w.setEnabled(allowed)
        else:
            self.position.update()
            self.error.update()
        for key,label in self.readouts.items():
            value=self._value(key)
            if key in ('Enabled','EnableCmd'):
                states=('Disabled','Enabled') if key=='Enabled' else ('Off','On')
                label.setText(states[int(value)] if value in (0,1) else 'Unknown')
            else:
                label.setText('—' if value is None else f'{value:.9g}')
        if self.stop_pending:
            if now>=self.stop_confirm_after and self.stop_sent and self._bit(3)==0 and self._bit(5)==0 and (not self.killing or (self._value('Enabled')==0 and self._value('EnableCmd')==0)):
                self.stop_pending=False
                self._unlock()
                self.status.setText(self.scan_failure or ('Drive disabled' if self.killing else 'Stopped'))
            return
        if self.tweak_pending:
            try:
                self._ready()
            except Exception as ex:
                self.stop_scan()
                self.scan_failure=f'Tweak aborted: {ex}'
                self.status.setText(self.scan_failure)
                return
            if now>=self.tweak_sent+0.25 and self._bit(3)==0 and self._bit(5)==0 and self._value('PosSet') is not None and abs(self._value('PosSet')-self.tweak_target)<=max(1e-8,abs(self.tweak_target)*1e-10):
                self.tweak_pending=False
                self.status.setText('Tweak complete')
            elif now>=self.tweak_deadline:
                self.stop_scan()
                self.scan_failure='Tweak timed out; STOP requested'
                self.status.setText(self.scan_failure)
            return
        if not self.active:
            return
        try:
            self._ready()
            if self._mode()!=self.scan_mode:
                raise RuntimeError('Native execute mode changed')
            if self.idle_until is not None:
                if self._bit(3)!=0 or self._bit(5)!=0:
                    raise RuntimeError('Unexpected motion during dwell')
                if self.pause_requested or self.paused:
                    if not self.paused:
                        self.paused=True
                        self.status.setText(f'Paused at {self.target:g}')
                    return
                if now>=self.idle_until:
                    self.index,self.direction=next_step(self.index,self.direction,len(self.points),self.use_snake)
                    self._move()
                return
            # Verify completion using native busy/moving and trajectory position,
            # not motor-record DMOV. The setpoint must reach the intended point.
            pos=self._value('PosSet')
            reached=pos is not None and abs(pos-self.target)<=max(1e-8,abs(self.target)*1e-10)
            if self._bit(3)==0 and self._bit(5)==0 and reached and now-self.sent>=0.25 and (self.auto_enable_timeout<=0 or self._value('Enabled')==1 or self.busy_seen_at>=self.sent):
                self.idle_until=now+self.dwell
                self.status.setText(f'Dwell at {self.target:g}')
            elif now-self.sent>max(10,4*abs(self.target-self.start_pos)/self.velo+4*self.velo/min(self.acc,self.dec))+self.auto_enable_timeout:
                raise RuntimeError('Native move timed out or target was not accepted')
        except Exception as ex:
            self.stop_scan()
            self.scan_failure=f'Scan aborted: {ex}; STOP requested if connected'
            self.status.setText(self.scan_failure)
            print(f'Tuning: {self.scan_failure}', flush=True)

    def closeEvent(self,event):
        if self.active or self.stop_pending or self.tweak_pending:
            if self.active or self.tweak_pending:
                self.stop_scan()
            if self.stop_pending and not self.demo:
                # Connection loss is not proof that the axis has stopped.
                # Permit an explicit local close without claiming STOP succeeded.
                disconnected = any(
                    self.pvs.get(key) is None or not self.pvs[key].connected
                    for key in ('Stat', 'Stop', 'Enabled', 'EnableCmd')
                )
                if disconnected:
                    answer = QtWidgets.QMessageBox.warning(
                        self, 'STOP not confirmed',
                        f'{self.base}: connection lost. STOP/drive state cannot be confirmed. '
                        'Closing this window does not stop the axis. Verify the axis locally. '
                        'Close the motion window anyway?',
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                        QtWidgets.QMessageBox.No)
                    if answer != QtWidgets.QMessageBox.Yes:
                        event.ignore()
                        self.status.setText('Disconnected — STOP not confirmed')
                        return
                    self.active = self.tweak_pending = self.stop_pending = False
                    self.paused = self.pause_requested = False
                    self._unlock()
                    self.status.setText('Closed without STOP confirmation — verify axis locally')
                else:
                    event.ignore()
                    self.status.setText('Waiting for STOP confirmation before closing')
                    return
        self.timer.stop()
        self._monitor_generation+=1
        self._monitor_running=False
        for pv in self.pvs.values():
            try:
                pv.clear_callbacks()
                pv.disconnect()
            except Exception:
                pass
        self.pvs.clear()
        self.latest.clear()
        super().closeEvent(event)
