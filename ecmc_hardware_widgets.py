"""Reusable native graphical summaries for standard ECMC hardware functions."""
from qt_compat import QtCore, QtGui, QtWidgets


class HardwareSymbol(QtWidgets.QWidget):
    """Schematic only: no inferred shaft angle, speed or encoder scaling."""
    def __init__(self, kind, parent=None):
        super().__init__(parent)
        self.kind = kind
        self.setFixedSize(58, 48)
        self.setToolTip("Drive schematic" if kind == "Drv" else "Encoder schematic")

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        pen = QtGui.QPen(self.palette().color(QtGui.QPalette.Text), 1.5)
        p.setPen(pen)
        p.setBrush(QtCore.Qt.NoBrush)
        if self.kind == "Drv":
            p.drawRoundedRect(QtCore.QRectF(3, 7, 22, 33), 3, 3)
            p.drawText(QtCore.QRectF(3, 7, 22, 33), QtCore.Qt.AlignCenter, "D")
            p.drawLine(25, 24, 34, 24)
            p.drawEllipse(QtCore.QRectF(34, 13, 21, 21))
            p.drawText(QtCore.QRectF(34, 13, 21, 21), QtCore.Qt.AlignCenter, "M")
        else:
            p.drawEllipse(QtCore.QRectF(3, 7, 34, 34))
            p.drawEllipse(QtCore.QRectF(16, 20, 8, 8))
            for x1, y1, x2, y2 in [(20,9,20,15),(20,33,20,39),(5,24,11,24),(29,24,35,24)]:
                p.drawLine(x1,y1,x2,y2)
            p.drawRect(QtCore.QRectF(39, 16, 7, 16))
            p.drawLine(46, 24, 54, 24)
        p.end()


class SignalValue(QtWidgets.QLabel):
    """A value with optional left-click edit; right-click remains independent."""
    def __init__(self, text, callback, parent=None):
        super().__init__(text, parent)
        self._callback = callback
        self._editable = False

    def set_editable(self, enabled):
        if self._editable == enabled:
            return
        self._editable = enabled
        self.setFrameShape(QtWidgets.QFrame.Box if enabled else QtWidgets.QFrame.NoFrame)
        self.setFrameShadow(QtWidgets.QFrame.Plain)
        if type(self) is SignalValue:
            # Use the current Qt palette rather than overriding text colours.
            # Readback updates may independently set a semantic foreground.
            self.setBackgroundRole(QtGui.QPalette.Base if enabled else QtGui.QPalette.Window)
            self.setAutoFillBackground(bool(enabled))
        self.update()

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._callback():
            event.accept()
            return
        super().mouseReleaseEvent(event)


def signal_role(kind, suffix):
    """Primary measurements, compact status indicators, then remaining signals."""
    if kind == "Enc" and suffix in ("PosAct", "PosAct02"):
        return "primary"
    if kind == "Drv" and suffix in ("Spd-RB", "PosCmd-RB", "CurAct", "TrqAct", "DS402State"):
        return "primary"
    if suffix.endswith("Alrm") or suffix in ("Rdy", "RdyStat", "RdyToEna", "ExtLtchOK", "CLtchOK"):
        return "status"
    return "detail"

class WordValue(SignalValue):
    """Raw word visualization; no assumed bit semantics or writable bit toggles."""
    def __init__(self, callback, width=16, bit_callback=None, allowed_bits=None):
        super().__init__("—", callback)
        self.bit_width = width
        self.bit_callback = bit_callback
        self.allowed_bits = set(range(width)) if allowed_bits is None else set(allowed_bits)
        self.bit_hit_y = (30, 46)
        self.word = None
        self.setMinimumHeight(48)
        self.setMinimumWidth(240)

    def set_word(self, value):
        try:
            raw = str(value).strip()
            number = int(raw, 16) if raw.lower().startswith("0x") else int(raw)
            if not 0 <= number < (1 << self.bit_width):
                raise ValueError("Outside displayed word range")
            self.word = number
        except (ValueError, TypeError, OverflowError):
            self.word = None
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(self.palette().color(QtGui.QPalette.Text))
        text = "—" if self.word is None else f"0x{self.word:04X}"
        if self._editable:
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        p.drawText(QtCore.QRectF(0, 0, self.width_px()-3, 18), QtCore.Qt.AlignRight, text)
        font = p.font()
        font.setPointSize(max(7, font.pointSize()-3))
        p.setFont(font)
        cell = self.width_px() / self.bit_width
        for i in range(self.bit_width):
            bit = self.bit_width - 1 - i
            x = i * cell
            p.setPen(self.palette().color(QtGui.QPalette.Text))
            p.drawText(QtCore.QRectF(x, 17, cell, 13), QtCore.Qt.AlignCenter, str(bit))
            color = "#87919b" if self.word is None else "#287bc0" if self.word & (1 << bit) else "#c2c8cd"
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(color))
            p.drawRoundedRect(QtCore.QRectF(x + 2, 32, max(2, cell - 4), 12), 2, 2)
        p.end()

    def mouseReleaseEvent(self, event):
        if (event.button() == QtCore.Qt.LeftButton and self.bit_callback is not None
                and self.bit_hit_y[0] <= event.pos().y() <= self.bit_hit_y[1]):
            if self._editable and self.word is not None and self.width_px() > 0:
                bit = self.bit_width-1-min(self.bit_width-1, max(0, int(event.pos().x()*self.bit_width/self.width_px())))
                if bit in self.allowed_bits:
                    self.bit_callback(self.word, bit)
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def width_px(self):
        return self.rect().width()

def boolean_value(value):
    return {"1": 1, "0": 0, "1.0": 1, "0.0": 0, "true": 1, "false": 0,
            "yes": 1, "no": 0}.get(str(value).strip().lower())

class BooleanValue(SignalValue):
    """Monitor-driven switch: never changes its displayed state optimistically."""
    def __init__(self, callback):
        super().__init__("", lambda: False)
        self.value = None
        self.toggle = callback
        self.setMinimumSize(68, 24)

    def set_value(self, value):
        new = boolean_value(value)
        if new != self.value:
            self.value = new
            self.update()

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        rect=QtCore.QRectF(4,(self.height()-15)/2,15,15)
        active=self.value==1
        color=QtGui.QColor('#26804b' if active else '#89939e')
        editable=self._editable and self.value is not None
        p.setPen(QtGui.QPen(QtGui.QColor('#287bc0') if editable else color,1.3))
        p.setBrush(self.palette().color(QtGui.QPalette.Base) if editable else color if self.value is not None else QtCore.Qt.NoBrush)
        p.drawRoundedRect(rect,2,2)
        if active:
            p.setPen(QtGui.QPen(QtGui.QColor('#26804b' if editable else 'white'),1.6))
            p.drawLine(QtCore.QPointF(rect.left()+3,rect.center().y()),QtCore.QPointF(rect.center().x()-1,rect.bottom()-4))
            p.drawLine(QtCore.QPointF(rect.center().x()-1,rect.bottom()-4),QtCore.QPointF(rect.right()-3,rect.top()+3))
        p.setPen(self.palette().color(QtGui.QPalette.Text))
        p.drawText(QtCore.QRectF(24,0,max(1,self.width()-24),self.height()),QtCore.Qt.AlignVCenter|QtCore.Qt.AlignLeft,'ON' if active else 'OFF' if self.value==0 else '—')
        p.end()

    def mouseReleaseEvent(self, event):
        if event.button() == QtCore.Qt.LeftButton and self._editable and self.value is not None:
            self.toggle(self.value, 1-self.value)
            event.accept()
            return
        super().mouseReleaseEvent(event)

class AnalogValue(SignalValue):
    """Raw numerical value with a small autoscaled history; no assumed engineering range."""
    def __init__(self, callback, command=False):
        super().__init__("—", callback)
        self.command = command
        self.history = []
        self.value = None
        self.setMinimumSize(110, 48)

    def set_value(self, value):
        import math
        try:
            n = float(value)
            if not math.isfinite(n):
                raise ValueError()
            self.value = n
            self.history.append(n)
            self.history = self.history[-60:]
        except (TypeError, ValueError, OverflowError):
            self.value = None
            self.history.clear()
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        if self._editable:
            p.fillRect(QtCore.QRectF(1,1,self.width()-2,25),self.palette().color(QtGui.QPalette.Base))
        p.setPen(QtGui.QColor("#26804b" if self.command else "#287bc0") if self.value is not None else self.palette().color(QtGui.QPalette.Text))
        font = p.font()
        font.setBold(True)
        font.setPointSize(max(13, font.pointSize()))
        p.setFont(font)
        p.drawText(QtCore.QRectF(2, 0, self.width()-4, 26), QtCore.Qt.AlignRight,
                   "—" if self.value is None else f"{self.value:.9g}")
        if self._editable:
            p.drawRect(self.rect().adjusted(0, 0, -1, -1))
        if len(self.history) > 1:
            lo, hi = min(self.history), max(self.history)
            span = hi-lo
            points = [QtCore.QPointF(3+i*(self.width()-6)/max(1,len(self.history)-1),
                        38 if span == 0 else 45-(v-lo)*15/span) for i,v in enumerate(self.history)]
            p.setPen(QtGui.QPen(QtGui.QColor("#287bc0"), 1.3))
            p.drawPolyline(QtGui.QPolygonF(points))
        p.end()

class BooleanStatus(SignalValue):
    """Read-only circular indicator, deliberately distinct from BooleanValue."""
    def __init__(self, active_color="#26804b", on_text="On", off_text="Off"):
        super().__init__("", lambda: False)
        self.value = None
        self.active_color = active_color
        self.on_text, self.off_text = on_text, off_text
        self.setMinimumSize(68, 18)

    def set_editable(self, enabled):
        # Status indicators cannot be armed.
        self.setCursor(QtCore.Qt.ArrowCursor)

    def set_value(self, value):
        self.value = boolean_value(value)
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        x = 5
        color = QtGui.QColor(self.active_color if self.value == 1 else "#89939e")
        p.setPen(QtGui.QPen(color, 1.3))
        p.setBrush(color if self.value is not None else QtCore.Qt.NoBrush)
        p.drawEllipse(QtCore.QRectF(x, (self.height()-10)/2, 10, 10))
        p.setPen(self.palette().color(QtGui.QPalette.Text))
        text = self.on_text if self.value == 1 else self.off_text if self.value == 0 else "—"
        p.drawText(QtCore.QRectF(x+15, 0, max(1,self.width()-x-15), self.height()),
                   QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter, text)
        p.end()


class AlarmSummary(QtWidgets.QLabel):
    """Always-visible status text, independent of control permissions."""
    def __init__(self, fixed_lines=None):
        super().__init__()
        self.setWordWrap(True)
        self.setTextFormat(QtCore.Qt.PlainText)
        self._summary = None
        if fixed_lines is not None:
            self.setSizePolicy(QtWidgets.QSizePolicy.Ignored, QtWidgets.QSizePolicy.Fixed)
            font = self.font()
            font.setBold(True)
            self.setFixedHeight(QtGui.QFontMetrics(font).lineSpacing()*fixed_lines+14)
            self.setAlignment(QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter)
        self.set_summary('unknown', 'Status unavailable')

    def set_summary(self, severity, text):
        if self._summary == (severity, text):
            return
        self._summary = severity, text
        color = {'fault':'#c43c3c','warning':'#b7791f','ok':'#26804b','unknown':'#78838e'}[severity]
        title = {'fault':'FAULT','warning':'WARNING','ok':'OK','unknown':'UNKNOWN'}[severity]
        self.setText(title + ' — ' + text)
        self.setToolTip(title + ' — ' + text)
        self.setStyleSheet('QLabel { border: 1px solid '+color+'; border-left: 4px solid '+color+'; padding: 5px; font-weight: bold; }')


def digital_pair_status(command, readback):
    a,b = boolean_value(command),boolean_value(readback)
    return 'Unknown' if a is None or b is None else 'Match' if a == b else 'Mismatch'


def signal_caption(name):
    labels = {'PosAct':'Actual position','PosAct02':'Secondary position',
              'Spd':'Velocity command','Spd-RB':'Velocity readback',
              'PosCmd':'Position command','PosCmd-RB':'Position readback',
              'Trq':'Torque command','Trq-RB':'Torque readback',
              'VelAct':'Actual velocity','TrqAct':'Actual torque',
              'PosDiff':'Following error','ErrAlrm':'Error','WrnAlrm':'Warning',
              'NotValid':'Encoder invalid','ExtLtchOK':'External latch ready',
              'CLtchOK':'Counter latch ready','Value':'Value','RB':'Readback'}
    if name in labels:
        return labels[name]
    if '-' in name:
        prefix,suffix = name.split('-',1)
        if suffix in labels:
            return prefix+' '+labels[suffix]
    return name

class CompactBit(BooleanStatus):
    """Small monitor-driven LED; optional command uses the existing checked write path."""
    def __init__(self, active_color="#26804b", callback=None):
        super().__init__(active_color)
        self.callback=callback
        self.setFixedSize(22,20)

    def set_editable(self, enabled):
        self._editable=bool(enabled and self.callback)
        self.update()

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        color=QtGui.QColor(self.active_color if self.value==1 else "#89939e")
        p.setPen(QtGui.QPen(QtGui.QColor("#287bc0") if self._editable else color,1.2))
        p.setBrush(self.palette().color(QtGui.QPalette.Base) if self._editable else color if self.value is not None else QtCore.Qt.NoBrush)
        if self.callback:
            p.drawRoundedRect(QtCore.QRectF(5,4,12,12),2,2)
        else:
            p.drawEllipse(QtCore.QRectF(6,5,10,10))
        if self.callback and self.value==1:
            p.setPen(QtGui.QPen(QtGui.QColor("#26804b" if self._editable else "white"),1.5))
            p.drawLine(7,10,10,13)
            p.drawLine(10,13,15,7)
        p.end()

    def mouseReleaseEvent(self,event):
        if event.button()==QtCore.Qt.LeftButton and self._editable and self.value is not None:
            self.callback(self.value,1-self.value)
            event.accept()
            return
        super().mouseReleaseEvent(event)


def is_bit_array(name):
    import re
    return bool(re.search(r'(?:^|-)(?:BI|BO)\d+-Arr(?:-RB)?$',name))

class DigitalArrayValue(WordValue):
    """Packed digital word: each indicator represents one bit."""
    def __init__(self,callback,bit_callback=None):
        super().__init__(callback,width=16,bit_callback=bit_callback)
        font=self.font()
        font.setPointSize(max(7,font.pointSize()-2))
        metrics=QtGui.QFontMetrics(font)
        self.setMinimumWidth(max(190,16*(metrics.horizontalAdvance('15')+3)))
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
        self.set_bit_labels(True)

    def set_bit_labels(self, visible):
        self.show_bit_labels=bool(visible)
        self.setFixedHeight(34 if visible else 16)
        self.bit_hit_y=(18,34) if visible else (0,16)
        self.update()
    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        font=p.font()
        font.setPointSize(max(7,font.pointSize()-2))
        p.setFont(font)
        cell=self.width_px()/16
        for i in range(16):
            bit=15-i
            x=i*cell
            p.setPen(self.palette().color(QtGui.QPalette.Text))
            if self.show_bit_labels:
                p.drawText(QtCore.QRectF(x,0,cell,16),QtCore.Qt.AlignCenter,str(bit))
            color=QtGui.QColor('#26804b' if self.word is not None and self.word & (1<<bit) else '#89939e')
            p.setPen(QtGui.QPen(QtGui.QColor('#287bc0') if self._editable else color,1))
            p.setBrush(self.palette().color(QtGui.QPalette.Base) if self._editable else color if self.word is not None else QtCore.Qt.NoBrush)
            rect=QtCore.QRectF(x+1,18 if self.show_bit_labels else 1,max(2,cell-2),13)
            p.drawRoundedRect(rect,2,2)
            if self._editable and self.word is not None and self.word & (1<<bit):
                p.setPen(QtGui.QPen(QtGui.QColor('#26804b'),1.5))
                p.drawLine(QtCore.QPointF(rect.left()+2,rect.center().y()),QtCore.QPointF(rect.center().x(),rect.bottom()-3))
                p.drawLine(QtCore.QPointF(rect.center().x(),rect.bottom()-3),QtCore.QPointF(rect.right()-2,rect.top()+3))
        p.end()
