"""Interactive target staging and limit editing; never commands motion directly."""
import math
from qt_compat import QtCore, QtGui, QtWidgets
from ecmc_axis_diagnostics import axis_status_value, axis_alarm_summary, decode_msta

def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (TypeError,ValueError,OverflowError):
        return None

def travel_status(values,native):
    """Readback-only graphical states, not physical switch coordinates."""
    def flag(key):
        value=axis_status_value(key,values.get(key))
        return int(value) if value in (0,1) else None
    severity,message=axis_alarm_summary(values,native)
    if native:
        sides=[(flag(h),flag(e),flag(s),flag(i)) for h,e,s,i in (
            ("-LimBwd","-SftLimBwdEna-RB","-SftLimBwdIlock","-SumIlockBwd"),
            ("-LimFwd","-SftLimFwdEna-RB","-SftLimFwdIlock","-SumIlockFwd"))]
        moving=flag("-Moving")
        velocity=number(values.get("-VelAct"))
        enabled=flag("-EnaAct")
    else:
        bits=decode_msta(values.get(".MSTA"))
        sides=[(flag(".LLS"),None,None,None),(flag(".HLS"),None,None,None)]
        moving=bits.get("Moving")
        velocity=None
        enabled=None
    return severity,message,sides,moving,velocity,enabled


class AxisPositionBar(QtWidgets.QWidget):
    def __init__(self,native,on_target=None,on_limit=None):
        super().__init__()
        self.native = native
        self.on_target,self.on_limit = on_target,on_limit
        self.armed = False
        self.pending = None
        self.values = {}
        self._line_height=max(16,self.fontMetrics().height()+2)
        self.setFixedHeight(3*self._line_height+36)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
        self.setToolTip("Blue: actual · cyan diamond: trajectory setpoint · green: target · purple: staged target. Red HW: active hard switch; yellow SW: soft-limit state. End indicators are status, not measured switch positions. Click track to stage; Move executes.")

    def set_values(self,values):
        if self.values != values:
            self.values = dict(values)
            severity,message,*_=travel_status(values,self.native)
            self.setToolTip("Blue: actual · cyan diamond: trajectory setpoint · green: target · purple: draft.\nRed: hard limit / interlock · yellow: soft limit. End markers indicate status, not switch coordinates.\n"+severity.upper()+": "+message)
            self.update()

    def set_armed(self,armed):
        if self.armed != bool(armed):
            self.armed = bool(armed)
            self.setCursor(QtCore.Qt.PointingHandCursor if armed else QtCore.Qt.ArrowCursor)
            self.update()

    def set_pending(self,value):
        pending = number(value)
        if pending != self.pending:
            self.pending = pending
            self.update()

    def mouseReleaseEvent(self,event):
        if event.button() != QtCore.Qt.LeftButton or not self.armed:
            return super().mouseReleaseEvent(event)
        left,right = 12.0,max(13.0,self.width()-12.0)
        px,py = event.pos().x(),event.pos().y()
        keys = ("-CfgDLLM","-CfgDHLM") if self.native else (".LLM",".HLM")
        low,high = (number(self.values.get(k)) for k in keys)
        limit_y=2*self._line_height+36
        if limit_y <= py <= limit_y+self._line_height and self.on_limit:
            text=f"{low:.6g}" if low is not None else ""
            high_text=f"{high:.6g}" if high is not None else ""
            if px<=left+self.fontMetrics().horizontalAdvance(text)+8:
                self.on_limit(keys[0])
            elif px>=right-self.fontMetrics().horizontalAdvance(high_text)-8:
                self.on_limit(keys[1])
            else:
                return super().mouseReleaseEvent(event)
        elif 2*self._line_height <= py < limit_y and self.on_target and low is not None and high is not None and high > low:
            fraction = max(0.0,min(1.0,(px-left)/(right-left)))
            self.on_target(low+fraction*(high-low))
        else:
            return super().mouseReleaseEvent(event)
        event.accept()

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        v=self.values
        native=self.native
        keys=("-PosAct","-TgtPosCmd","-CfgDLLM","-CfgDHLM") if native else (".RBV",".VAL",".LLM",".HLM")
        actual,target,low,high=(number(v.get(k)) for k in keys)
        severity,message,sides,moving,velocity,enabled=travel_status(v,native)
        fg=self.palette().color(QtGui.QPalette.Text)
        red=QtGui.QColor("#c43c3c")
        yellow=QtGui.QColor("#d6a324")
        gray=QtGui.QColor("#89939e")
        blue=QtGui.QColor("#287bc0")
        green=QtGui.QColor("#26804b")
        if severity in ("fault","warning"):
            wash=QtGui.QColor(red if severity=="fault" else yellow)
            wash.setAlpha(35)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(wash)
            p.drawRoundedRect(QtCore.QRectF(self.rect()).adjusted(1,1,-1,-1),5,5)
        left,right=12.0,max(13.0,self.width()-12.0)
        h=self._line_height
        y=2*h+16.0
        def side_caption(side):
            hard,ena,soft,interlock=side
            return ("HW "+("?" if hard is None else "ON" if hard else "OK")
                    + (" · SW "+("ACTIVE" if soft==1 else "?" if ena is None or soft is None else "ON" if ena else "OFF") if native else "")
                    + (" · ILK" if interlock==1 else ""))
        for idx,side in enumerate(sides):
            hard,ena,soft,interlock=side
            x0=left if idx==0 else right
            align=QtCore.Qt.AlignLeft if idx==0 else QtCore.Qt.AlignRight
            bounds=QtCore.QRectF(left if idx==0 else self.width()/2,0,(right-left)/2,h)
            p.setPen(red if hard==1 or interlock==1 else yellow if soft==1 else fg)
            p.drawText(bounds,align,p.fontMetrics().elidedText(side_caption(side),QtCore.Qt.ElideRight,int(bounds.width())))
            if hard==1 or interlock==1 or soft==1:
                tint=QtGui.QColor(red if hard==1 or interlock==1 else yellow)
                tint.setAlpha(65)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(tint)
                p.drawRoundedRect(QtCore.QRectF(x0-5 if idx==0 else x0-13,y-13,18,26),3,3)
            p.setPen(QtGui.QPen(red if hard==1 else gray,4 if hard==1 else 2))
            p.drawLine(QtCore.QPointF(x0,y-12),QtCore.QPointF(x0,y+12))
            if interlock==1:
                p.setBrush(red)
                p.setPen(QtCore.Qt.NoPen)
                sign=1 if idx==0 else -1
                p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(x0+sign*12,y-10),QtCore.QPointF(x0+sign*20,y-5),QtCore.QPointF(x0+sign*12,y)]))
            if native:
                x1=x0+(6 if idx==0 else -6)
                p.setPen(QtGui.QPen(yellow if soft==1 or ena==1 else gray,4 if soft==1 else 2,
                                    QtCore.Qt.SolidLine if ena==1 or soft==1 else QtCore.Qt.DashLine))
                p.drawLine(QtCore.QPointF(x1,y-8),QtCore.QPointF(x1,y+8))
        if low is None or high is None or high<=low:
            p.setPen(fg)
            p.drawText(QtCore.QRectF(left+10,2*h,max(1,right-left-20),36),QtCore.Qt.AlignCenter,"Position range unavailable")
            return
        def x(value):
            return left+(right-left)*max(0.0,min(1.0,(value-low)/(high-low)))
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(gray)
        p.drawRoundedRect(QtCore.QRectF(left+8,y-3,max(1,right-left-16),6),3,3)
        if actual is not None and target is not None:
            a,b=sorted((x(actual),x(target)))
            tint=QtGui.QColor(green)
            tint.setAlpha(90)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(tint)
            p.drawRoundedRect(QtCore.QRectF(a,y-4,b-a,8),3,3)
        if actual is not None:
            pos=x(actual)
            outside=(actual<low or actual>high)
            carriage=red if outside else blue
            p.setPen(QtGui.QPen(carriage,1))
            p.setBrush(carriage)
            p.drawRoundedRect(QtCore.QRectF(pos-6,y-12,12,23),3,3)
            p.setPen(QtGui.QPen(QtGui.QColor("#ffffff"),1.2))
            p.drawLine(QtCore.QPointF(pos,y-7),QtCore.QPointF(pos,y+6))
            if moving==1 and velocity is not None and velocity!=0:
                sign=1 if velocity>0 else -1
                tip=pos+sign*23
                if left+3<=tip<=right-3:
                    p.setPen(QtGui.QPen(blue,2))
                    p.drawLine(QtCore.QPointF(pos+sign*9,y-15),QtCore.QPointF(tip,y-15))
                    p.drawLine(QtCore.QPointF(tip-sign*5,y-19),QtCore.QPointF(tip,y-15))
                    p.drawLine(QtCore.QPointF(tip-sign*5,y-11),QtCore.QPointF(tip,y-15))
        setpoint=number(v.get("-PosSet")) if native else None
        if setpoint is not None:
            pos=x(setpoint)
            p.setPen(QtGui.QPen(QtGui.QColor("#0891b2"),2))
            p.setBrush(self.palette().color(QtGui.QPalette.Base))
            p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(pos,y-9),QtCore.QPointF(pos+4,y-5),QtCore.QPointF(pos,y-1),QtCore.QPointF(pos-4,y-5)]))
        if target is not None:
            pos=x(target)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(green)
            p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(pos,y+5),QtCore.QPointF(pos-5,y+14),QtCore.QPointF(pos+5,y+14)]))
        if self.pending is not None and (target is None or not math.isclose(self.pending,target,rel_tol=1e-10,abs_tol=1e-12)):
            pos=x(self.pending)
            p.setPen(QtGui.QPen(QtGui.QColor("#8661c5"),2,QtCore.Qt.DashLine))
            p.drawLine(QtCore.QPointF(pos,y-12),QtCore.QPointF(pos,y+12))
        p.setPen(fg)
        p.drawText(QtCore.QRectF(left,2*h+36,(right-left)/2,h),QtCore.Qt.AlignLeft,f"{low:.6g}")
        p.drawText(QtCore.QRectF((left+right)/2,2*h+36,(right-left)/2,h),QtCore.Qt.AlignRight,f"{high:.6g}")
        center=("Moving "+("→" if velocity is not None and velocity>0 else "←" if velocity is not None and velocity<0 else "↔")
                if moving==1 else "Disabled" if enabled==0 else "Idle" if moving==0 else "State ?")
        if native:
            if v.get("-HomeSwitch")==1: center+=" · HOME SW"
            if v.get("-Homed")==0: center+=" · Not homed"
        else:
            bits=decode_msta(v.get(".MSTA"))
            if bits.get("Home switch")==1: center+=" · HOME SW"
        distinct_draft=self.pending is not None and (target is None or not math.isclose(self.pending,target,rel_tol=1e-10,abs_tol=1e-12))
        if distinct_draft: center+=" · Draft"
        center_rect=QtCore.QRectF(left+10,h,max(1,right-left-20),h)
        p.drawText(center_rect,QtCore.Qt.AlignCenter,p.fontMetrics().elidedText(center,QtCore.Qt.ElideRight,int(center_rect.width())))
        if actual is not None and target is not None:
            unit=v.get("-TgtPosCmd.EGU" if native else ".EGU")
            unit=" "+str(unit).strip() if unit else ""
            distance=target-actual
            text=f"Target Δ {distance:+.6g}{unit}"
            if distinct_draft:
                text+=f"  ·  Draft Δ {self.pending-actual:+.6g}{unit}"
            p.setPen(fg)
            bounds=QtCore.QRectF(left,2*h+36,right-left,h)
            # Keep distance in the middle, clear of the numeric end labels.
            bounds.adjust(p.fontMetrics().horizontalAdvance(f"{low:.6g}")+8,0,-p.fontMetrics().horizontalAdvance(f"{high:.6g}")-8,0)
            if bounds.width()>20:
                p.drawText(bounds,QtCore.Qt.AlignCenter,p.fontMetrics().elidedText(text,QtCore.Qt.ElideRight,int(bounds.width())))
        p.end()

class AxisStatusIcon(QtWidgets.QLabel):
    """Semantic read-only badge with explicit unavailable state."""
    def __init__(self,caption,glyph,key,active_bad=False):
        super().__init__()
        self.caption,self.glyph,self.key,self.active_bad = caption,glyph,key,active_bad
        self.setToolTip(caption)
        self.set_values({})

    def set_values(self,values):
        raw=number(values.get(self.key))
        active=None if raw is None else bool(raw)
        rt_fault=self.key=="-InRT" and active is False
        color="#89939e" if active is None else "#c43c3c" if rt_fault or (active and self.active_bad) else "#26804b" if active else "#89939e"
        text=f"{self.glyph} {self.caption}"
        if active is None:
            text+=" ?"
        if self.text()!=text:
            self.setText(text)
        style=f"color: {color}; padding: 1px 2px;"+(" font-weight: bold;" if rt_fault or (active and self.active_bad) else "")
        if self.styleSheet()!=style:
            self.setStyleSheet(style)
        self.setToolTip(f"{self.caption}: {'unavailable' if active is None else 'active' if active else 'inactive'}")
