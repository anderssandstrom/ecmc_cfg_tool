"""Interactive target staging and limit editing; never commands motion directly."""
import math
import time
from collections import deque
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
        self._line_height=max(18,self.fontMetrics().height()+6)
        self.setFixedHeight(4*self._line_height+42)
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
        p.setClipRect(self.rect())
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
        p.drawText(QtCore.QRectF(left,2*h+36,(right-left)/2,h),QtCore.Qt.AlignLeft|QtCore.Qt.AlignVCenter,f"{low:.6g}")
        p.drawText(QtCore.QRectF((left+right)/2,2*h+36,(right-left)/2,h),QtCore.Qt.AlignRight|QtCore.Qt.AlignVCenter,f"{high:.6g}")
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
            # Dedicated distance row below both limit labels, with bottom padding.
            bounds=QtCore.QRectF(left,3*h+36,right-left,h)
            if bounds.width()>20:
                p.drawText(bounds,QtCore.Qt.AlignCenter,p.fontMetrics().elidedText(text,QtCore.Qt.ElideRight,int(bounds.width())))
        p.end()

class CompactAxisPositionBar(AxisPositionBar):
    """One-line travel/limit graphic; dragging stages, never executes."""
    def __init__(self,native,on_target=None,on_limit=None):
        super().__init__(native,on_target,on_limit)
        self.setFixedHeight(30)
        self._dragging=False
        self._drag_bounds=None

    def _range(self):
        keys=("-CfgDLLM","-CfgDHLM") if self.native else (".LLM",".HLM")
        low,high=(number(self.values.get(k)) for k in keys)
        return (low,high) if low is not None and high is not None and high>low else None

    def _display_range(self):
        if self._dragging and self._drag_bounds:
            return self._drag_bounds
        bounds=self._range()
        if bounds:
            return bounds
        keys=("-PosAct","-PosSet","-TgtPosCmd") if self.native else (".RBV",".VAL")
        values=[v for v in (number(self.values.get(k)) for k in keys) if v is not None]
        if self.pending is not None: values.append(self.pending)
        if not values: return None
        lo,hi=min(values),max(values)
        step=abs(number(self.values.get("-TwkDstCmd" if self.native else ".TWV")) or 0)
        pad=max((hi-lo)*.2,step,abs(hi)*1e-6,1e-6)
        return lo-pad,hi+pad

    def _track(self):
        return 26.,max(27.,self.width()-26.)

    def _stage_at(self,event):
        bounds=self._display_range()
        if not self.armed or not bounds or not self.on_target:
            return False
        left,right=self._track()
        fraction=max(0.,min(1.,(event.pos().x()-left)/(right-left)))
        self.on_target(bounds[0]+fraction*(bounds[1]-bounds[0]))
        event.accept()
        return True

    def mousePressEvent(self,event):
        left,right=self._track()
        if event.button()==QtCore.Qt.LeftButton and left<=event.pos().x()<=right:
            self._drag_bounds=self._display_range()
            self._dragging=bool(self.armed and self._drag_bounds and self.on_target)
            if self._dragging: self._stage_at(event)
            if self._dragging: return
        super(AxisPositionBar,self).mousePressEvent(event)

    def mouseMoveEvent(self,event):
        if self._dragging and event.buttons() & QtCore.Qt.LeftButton:
            if self._stage_at(event): return
        super(AxisPositionBar,self).mouseMoveEvent(event)

    def mouseReleaseEvent(self,event):
        if event.button()==QtCore.Qt.LeftButton and self._dragging:
            staged=self._stage_at(event)
            self._dragging=False
            self._drag_bounds=None
            if staged: return
        super(AxisPositionBar,self).mouseReleaseEvent(event)

    def set_armed(self,armed):
        super().set_armed(bool(armed and self._display_range()))
        if not self.armed:
            self._dragging=False
            self._drag_bounds=None

    def set_values(self,values):
        super().set_values(values)
        severity,message,sides,*_=travel_status(values,self.native)
        details=[]
        for side,(hard,ena,soft,ilk) in zip(("Reverse","Forward"),sides):
            details.append(f"{side}: HW={hard}, SW enabled={ena}, SW active={soft}, interlock={ilk}")
        bounds=self._range()
        self.setToolTip("Blue actual · cyan setpoint · green target · purple draft. Red limit/fault; amber soft limit; grey unavailable/off.\\n"+message+"\\n"+"\\n".join(details)+"\\n"+(f"Range {bounds[0]:.6g} … {bounds[1]:.6g}. Drag to stage; Move executes." if bounds else "Auto display range (not soft limits). Drag to stage; Move executes."))

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        left,right=self._track()
        y=self.height()/2
        severity,_,sides,*_=travel_status(self.values,self.native)
        gray="#89939e"; red="#c43c3c"; green="#26804b"; amber="#d6a324"
        p.setPen(QtCore.Qt.NoPen)
        p.setBrush(QtGui.QColor(red if severity=="fault" else amber if severity=="warning" else green if severity=="ok" else gray))
        p.drawEllipse(QtCore.QPointF(self.width()/2,4),3,3)
        for i,(hard,ena,soft,ilk) in enumerate(sides):
            x=left if i==0 else right
            sign=1 if i==0 else -1
            for dx,color in ((-sign*14,red if hard==1 else green if hard==0 else gray),
                             (-sign*7,red if soft==1 else amber if ena==1 else gray),
                             (0,red if ilk==1 else green if ilk==0 else gray)):
                p.setBrush(QtGui.QColor(color))
                p.drawRoundedRect(QtCore.QRectF(x+dx-2,y-8,4,16),1,1)
        bounds=self._display_range()
        p.setPen(QtGui.QPen(QtGui.QColor(gray),2,QtCore.Qt.SolidLine if self._range() else QtCore.Qt.DashLine))
        p.drawLine(QtCore.QPointF(left,y),QtCore.QPointF(right,y))
        if bounds:
            low,high=bounds
            def x(value):
                return left+(right-left)*max(0.,min(1.,(value-low)/(high-low)))
            actual=number(self.values.get("-PosAct" if self.native else ".RBV"))
            target=number(self.values.get("-TgtPosCmd" if self.native else ".VAL"))
            setpoint=number(self.values.get("-PosSet")) if self.native else None
            if actual is not None:
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor("#287bc0"))
                p.drawRoundedRect(QtCore.QRectF(x(actual)-4,y-6,8,12),2,2)
            if setpoint is not None:
                pos=x(setpoint)
                p.setPen(QtCore.Qt.NoPen)
                p.setBrush(QtGui.QColor("#0891b2"))
                p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(pos,y-8),QtCore.QPointF(pos+4,y-4),QtCore.QPointF(pos,y),QtCore.QPointF(pos-4,y-4)]))
            for val,color in ((target,green),(self.pending,"#8661c5")):
                if val is not None:
                    pos=x(val)
                    p.setPen(QtCore.Qt.NoPen)
                    p.setBrush(QtGui.QColor(color))
                    p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(pos,y+2),QtCore.QPointF(pos-5,y+11),QtCore.QPointF(pos+5,y+11)]))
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


class LivePositionTrend(QtWidgets.QWidget):
    """Small host-side rolling plot, sampled from existing GUI readbacks."""
    def __init__(self,native,parent=None):
        super().__init__(parent)
        self.fields=(("-PosAct","Actual","#287bc0"),("-PosSet","Setpoint","#0891b2"),("-TgtPosCmd","Target","#26804b")) if native else ((".RBV","Actual","#287bc0"),(".VAL","Target","#26804b"))
        self.native=native
        self.position_fields=self.fields
        self.all_fields=self.fields+((("-PosErr","Following error","#b7791f"),("-VelAct","Velocity","#287bc0")) if native else ())
        self.mode="Position"
        self.history=deque(maxlen=160)
        self.unit=""
        self.limit_text=""
        self.setFixedHeight(112)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding,QtWidgets.QSizePolicy.Fixed)
        self.setToolTip("Last 20 seconds of GUI position samples (5 Hz), not synchronous DAQ.")

    def clear(self):
        self.history.clear()
        self.limit_text=""
        self.update()

    def set_mode(self,mode):
        self.mode=mode
        self.fields=self.position_fields if mode=="Position" else tuple(f for f in self.all_fields if f[1]==mode)
        self.update()

    def append(self,samples):
        now=time.monotonic()
        self.history.append((now,tuple(number(samples.get(k)) for k,_,_ in self.all_fields)))
        while self.history and self.history[0][0]<now-20:
            self.history.popleft()
        self.unit=str(samples.get("-TgtPosCmd.EGU" if self.native else ".EGU") or "")
        self.update()

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        fg=self.palette().color(QtGui.QPalette.Text)
        p.fillRect(self.rect(),self.palette().color(QtGui.QPalette.Base))
        fm=p.fontMetrics()
        h=fm.height()+2
        p.setPen(fg)
        p.drawText(5,h,self.mode+(" ["+self.unit+("/s" if self.mode=="Velocity" else "")+"]" if self.unit else "")+" · 20 s")
        x=max(140,self.width()-sum(fm.horizontalAdvance(label)+22 for _,label,_ in self.fields)-6)
        for _,label,color in self.fields:
            p.setPen(QtGui.QPen(QtGui.QColor(color),2))
            p.drawLine(x,h-5,x+12,h-5)
            p.setPen(fg)
            p.drawText(x+15,h,label)
            x+=fm.horizontalAdvance(label)+22
        indices=[self.all_fields.index(f) for f in self.fields]
        values=[row[j] for _,row in self.history for j in indices if row[j] is not None]
        if not values:
            p.drawText(self.rect(),QtCore.Qt.AlignCenter,"Waiting for position data")
        else:
            lo,hi=min(values),max(values)
            pad=max((hi-lo)*.08,abs(hi)*1e-8,1e-9)
            lo,hi=lo-pad,hi+pad
            labels=[format(v,'.6g') for v in (hi,lo)]
            left=max(48,max(fm.horizontalAdvance(v) for v in labels)+8)
            rect=QtCore.QRectF(left,h+4,max(1,self.width()-left-8),max(1,self.height()-2*h-9))
            grid=QtGui.QColor(fg)
            grid.setAlpha(40)
            p.setPen(grid)
            for i in range(5):
                x=rect.left()+rect.width()*i/4
                p.drawLine(QtCore.QPointF(x,rect.top()),QtCore.QPointF(x,rect.bottom()))
            for i in range(3):
                y=rect.top()+rect.height()*i/2
                p.drawLine(QtCore.QPointF(rect.left(),y),QtCore.QPointF(rect.right(),y))
            p.setPen(fg)
            p.drawText(3,int(rect.top()+fm.ascent()),labels[0])
            p.drawText(3,int(rect.bottom()),labels[1])
            p.drawText(int(rect.left()),int(rect.bottom()+h),"-20 s")
            p.drawText(int(rect.right()-fm.horizontalAdvance("0 s")),int(rect.bottom()+h),"0 s")
            now=self.history[-1][0]
            p.save()
            p.setClipRect(rect.adjusted(-1,-1,1,1))
            for j,(_,label,color) in enumerate(self.fields):
                pen=QtGui.QPen(QtGui.QColor(color),2 if j==0 else 1.3)
                if label=="Target": pen.setStyle(QtCore.Qt.DashLine)
                p.setPen(pen)
                previous=None
                for stamp,row in self.history:
                    val=row[indices[j]]
                    if val is None:
                        previous=None
                        continue
                    point=QtCore.QPointF(rect.right()+(stamp-now)*rect.width()/20,rect.bottom()-(val-lo)*rect.height()/(hi-lo))
                    if previous is not None: p.drawLine(previous,point)
                    else: p.drawPoint(point)
                    previous=point
            p.restore()
        p.end()
