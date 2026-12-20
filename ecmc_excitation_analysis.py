"""Read-only analysis of successful synchronized position excitation runs."""
import csv
import json
import math
import zipfile
from pathlib import Path
from ecmc_tuning_qt import QtWidgets, QtCore, QtGui
from autotune.notch import notch_candidate, response_features


def frequency_rows(rows):
    """Step traces remain stored; chirp bins are exploratory frequency overlays."""
    output=[]
    for row in rows:
        if row.get("mode") == "step": continue
        if row.get("mode") == "chirp": output.extend(row.get("response", []))
        else: output.append(row)
    return output


class BodePlot(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = []
        self.features = None
        self.magnitude_mode = 'db'
        self.reference = []
        self.comparisons = []
        self.setMinimumHeight(240)

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        p.setPen(self.palette().text().color())
        if not self.rows and not self.reference and not self.comparisons:
            p.drawText(self.rect(), QtCore.Qt.AlignCenter, "Run an excitation to acquire frequency response")
            return
        left, right = 65, self.width()-20
        top, height = 25, max(35, (self.height()-85)/2)
        xs = [math.log10(r["frequency"]) for r in self.rows]
        all_x = xs + [math.log10(r["frequency"]) for r in self.reference] + [math.log10(r["frequency"]) for _,rows,_ in self.comparisons for r in rows]
        lo, hi = min(all_x), max(all_x)
        if hi-lo < .5:
            mid = (lo+hi)/2
            lo, hi = mid-.25, mid+.25
        mode=self.magnitude_mode
        scale=100 if mode=='percent' else 1
        gain_label={'db':'Gain [dB]','linear':'Gain [Act/Set]','percent':'Tracking [%]'}[mode]
        def magnitude(db):
            return db if mode=='db' else scale*10**(db/20)
        for n, (key, label, color) in enumerate((
                ("gain_db", gain_label, "#287bc0"),
                ("phase_deg", "Phase [deg]", "#d06d22"))):
            y0 = top+n*(height+30)
            def value(r):
                return magnitude(r[key]) if n==0 else r[key]
            ys = [value(r) for r in self.rows]
            all_y = ys + [value(r) for r in self.reference] + [value(r) for _,rows,_ in self.comparisons for r in rows]
            if n==0 and self.features:
                all_y += [magnitude(g) for _,g in self.features['curve']]
            low, high = min(all_y+[0]), max(all_y+[0])
            pad = max((high-low)*.1, (1 if mode=='db' else .01*scale) if n==0 else 5)
            low, high = (0 if n==0 and mode!='db' else low-pad), high+pad
            p.setPen(self.palette().text().color())
            p.drawText(5, int(y0-6), label)
            for i in range(5):
                y = y0+height*i/4
                p.setPen(self.palette().mid().color())
                p.drawLine(QtCore.QPointF(left,y),QtCore.QPointF(right,y))
                p.setPen(self.palette().text().color())
                p.drawText(5,int(y+4),f"{high-(high-low)*i/4:.3g}")
                x = left+(right-left)*i/4
                p.setPen(self.palette().mid().color())
                p.drawLine(QtCore.QPointF(x,y0),QtCore.QPointF(x,y0+height))
                if n==1:
                    p.setPen(self.palette().text().color())
                    p.drawText(QtCore.QRectF(x-28,y0+height+3,56,20),
                               QtCore.Qt.AlignCenter,f"{10**(lo+(hi-lo)*i/4):.3g}")
            if self.reference:
                p.setPen(QtGui.QPen(QtGui.QColor("#888888"),1.5))
                for r in self.reference:
                    x=left+(math.log10(r["frequency"])-lo)/(hi-lo)*(right-left)
                    y=y0+(high-value(r))/(high-low)*height
                    p.drawRect(QtCore.QRectF(x-3,y-3,6,6))
            for name,rows,color_ref in self.comparisons:
                p.setPen(QtGui.QPen(QtGui.QColor(color_ref),1.5))
                for r in rows:
                    x=left+(math.log10(r["frequency"])-lo)/(hi-lo)*(right-left)
                    y=y0+(high-value(r))/(high-low)*height
                    p.drawRect(QtCore.QRectF(x-3,y-3,6,6))
            if self.features:
                for key_feature, label_feature in (("dip","Dip"),("peak","Peak")):
                    f=self.features.get(key_feature)
                    if f is not None:
                        x=left+(math.log10(f)-lo)/(hi-lo)*(right-left)
                        p.setPen(QtGui.QPen(self.palette().text().color(),1,QtCore.Qt.DotLine))
                        p.drawLine(QtCore.QPointF(x,y0),QtCore.QPointF(x,y0+height))
                        if n==0:
                            p.drawText(QtCore.QPointF(x+3,y0+13),f"{label_feature} {f:.3g} Hz")
            if n==0 and self.features:
                p.setPen(QtGui.QPen(self.palette().text().color(),1,QtCore.Qt.DashLine))
                curve=[QtCore.QPointF(left+(math.log10(f)-lo)/(hi-lo)*(right-left),y0+(high-magnitude(g))/(high-low)*height) for f,g in self.features["curve"]]
                p.drawPolyline(QtGui.QPolygonF(curve))
            p.setPen(QtGui.QPen(QtGui.QColor(color),2))
            for x,y,r in zip(xs,ys,self.rows):
                quality = r.get('coherence', min(r.get('r2_set',0),r.get('r2_actual',0)))
                p.setPen(QtGui.QPen(QtGui.QColor(color if quality>=.95 else '#d97706' if quality>=.8 else '#dc2626'),2))
                point = QtCore.QPointF(left+(x-lo)/(hi-lo)*(right-left),
                                       y0+(high-y)/(high-low)*height)
                if quality>=.95:
                    p.drawEllipse(point,4,4)
                else:
                    p.drawLine(point+QtCore.QPointF(-4,-4),point+QtCore.QPointF(4,4))
                    p.drawLine(point+QtCore.QPointF(-4,4),point+QtCore.QPointF(4,-4))
        p.setPen(self.palette().text().color())
        p.drawText(QtCore.QRectF(left,self.height()-20,right-left,20),
                   QtCore.Qt.AlignCenter,"Frequency [Hz] (log)")


class FitTrace(QtWidgets.QWidget):
    def __init__(self, trace, parent=None):
        super().__init__(parent)
        self.trace=trace
        self.setMinimumSize(650,350)

    def paintEvent(self,event):
        p=QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        t=self.trace["t"]
        if not t: return
        for i,(keys,label) in enumerate(((("actual","fitted"),"Actual (blue) / command (orange)" if self.trace.get("command") else "Actual (blue) / fitted with drift (orange)"),(("residual",),"Tracking error (actual − command)" if self.trace.get("command") else "Residual"))):
            x0,x1=65,self.width()-15
            h=(self.height()-100)/2
            y0=35+i*(h+45)
            vals=[v for k in keys for v in self.trace[k]]
            lo,hi=min(vals),max(vals)
            pad=max((hi-lo)*.05,1e-12)
            lo,hi=lo-pad,hi+pad
            p.setPen(self.palette().text().color())
            p.drawText(5,int(y0-17),label)
            for j in range(3):
                y=y0+h*j/2
                p.setPen(self.palette().mid().color())
                p.drawLine(QtCore.QPointF(x0,y),QtCore.QPointF(x1,y))
                p.setPen(self.palette().text().color())
                p.drawText(3,int(y+4),f"{hi-(hi-lo)*j/2:.3g}")
            for k,color in zip(keys,("#287bc0","#d06d22")):
                p.setPen(QtGui.QPen(QtGui.QColor(color),1.5))
                points=[QtCore.QPointF(x0+(a-t[0])/max(t[-1]-t[0],1e-12)*(x1-x0),y0+(hi-b)/(hi-lo)*h) for a,b in zip(t,self.trace[k])]
                p.drawPolyline(QtGui.QPolygonF(points))
        p.setPen(self.palette().text().color())
        p.drawText(65,self.height()-4,f"Time: {t[0]:.3g} to {t[-1]:.3g} s")


class ExcitationAnalysis(QtWidgets.QWidget):
    columns = (("mode","Mode"),("frequency","Hz"),("amplitude","Amplitude"),
               ("gain","Gain"),("gain_db","Gain [dB]"),("phase_deg","Phase [deg]"),
               ("r2_set","R² set"),("r2_actual","R² actual"),
               ("r2_detrended","R² detrended"),("drift_per_s","Drift / s"),("detrended_gain_db","Detrended dB"),("detrended_phase_deg","Detrended phase"),("error_rms","RMS error"),("error_peak","Peak error"),
               ("quality","Quality"),("residual_rms","Residual RMS"),("residual_peak_hz","Residual peak Hz"),("settling_cycles","Settling cycles"),("cycles","Cycles"),("sample_rate","Sample Hz"),("samples","Samples"))

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows=[]
        self.reference=[]
        self.session={}
        self.comparisons=[]
        self.acquiring=False
        layout=QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(5,5,5,5)
        layout.setSpacing(4)
        self.chart_heading=QtWidgets.QLabel("Frequency response")
        self.chart_heading.setToolTip("Circles: good; orange crosses: investigate; red crosses: poor; grey squares: reference")
        layout.addWidget(self.chart_heading)
        self.plot=BodePlot(self)
        display=QtWidgets.QHBoxLayout()
        self.magnitude_label=QtWidgets.QLabel('Magnitude')
        display.addWidget(self.magnitude_label)
        self.magnitude_mode=QtWidgets.QComboBox()
        for label,mode in (('dB','db'),('Linear gain','linear'),('Tracking %','percent')):
            self.magnitude_mode.addItem(label,mode)
        self.magnitude_mode.setToolTip('Display units only; identification and saved results are unchanged.')
        self.magnitude_mode.currentIndexChanged.connect(self._magnitude_changed)
        display.addWidget(self.magnitude_mode)
        display.addStretch()
        layout.addLayout(display)
        layout.addWidget(self.plot,1)
        self.waveform_choice=QtWidgets.QComboBox()
        self.waveform_choice.setToolTip("Select a completed step or chirp to view its analysis.")
        self.waveform_choice.currentIndexChanged.connect(self.show_waveform_result)
        layout.addWidget(self.waveform_choice)
        self.reanalyse_button=QtWidgets.QPushButton("Reanalyse selected step")
        self.reanalyse_button.setToolTip("Recalculate metrics from saved synchronized samples; no acquisition or IOC writes.")
        self.reanalyse_button.clicked.connect(self.reanalyse_step)
        layout.addWidget(self.reanalyse_button)
        self.reanalyse_button.hide()
        self.waveform_summary=QtWidgets.QLabel()
        self.waveform_summary.setWordWrap(True)
        layout.addWidget(self.waveform_summary)
        self.metric_cards=QtWidgets.QWidget()
        cards=QtWidgets.QGridLayout(self.metric_cards)
        cards.setContentsMargins(0,0,0,0)
        self.metric_values={}
        self.metric_units={}
        for i,(key,title,unit,tip) in enumerate((
            ('rise_time_s','Rise time','s','Actual position from 10% to 90% of the step.'),
            ('settling_time_s','Settling time','s','Time to remain within ±2% before the return.'),
            ('overshoot_percent','Overshoot','%','Peak above the commanded target.'),
            ('steady_state_error_egu','Steady-state error','EGU','Command minus actual; positive means undershoot. Requires a stable final hold.'),
            ('response_delay_s','Response onset','s','Sustained 2% / noise-threshold crossing, not pure transport delay.'),
            ('damping_ratio_estimate','Damping (estimate)','','Indicative second-order estimate; requires resolved overshoot and a stable final level.'))):
            card=QtWidgets.QFrame()
            card.setStyleSheet('QFrame { background: palette(alternate-base); border-radius: 5px; }')
            column=QtWidgets.QVBoxLayout(card)
            column.addWidget(QtWidgets.QLabel(title))
            value=QtWidgets.QLabel('—')
            value.setStyleSheet('font-size: 18px; font-weight: bold;')
            value.setToolTip(tip)
            column.addWidget(value)
            cards.addWidget(card,i//3,i%3)
            self.metric_values[key]=value
            self.metric_units[key]=unit
        layout.addWidget(self.metric_cards)
        self.metric_cards.hide()
        self.step_trace=FitTrace(dict(t=[],actual=[],fitted=[],residual=[],command=True),self)
        layout.addWidget(self.step_trace,1)
        self.waveform_choice.hide()
        self.waveform_summary.hide()
        self.step_trace.hide()
        self.table=QtWidgets.QTableWidget(0,len(self.columns))
        self.table.setHorizontalHeaderLabels([label for _,label in self.columns])
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.verticalHeader().hide()
        details=self.details=QtWidgets.QPushButton('Show details')
        details.setCheckable(True)
        details.toggled.connect(self.table.setVisible)
        details.toggled.connect(self.show_waveform_result)
        details.toggled.connect(lambda checked: details.setText('Hide details' if checked else 'Show details'))
        layout.addWidget(details)
        layout.addWidget(self.table,1)
        self.table.hide()
        self.notch=QtWidgets.QLabel("Notch candidate: acquire at least five well-fitted points around a resonance")
        self.notch.setWordWrap(True)
        self.notch.setToolTip("Suggestion only. Verify mechanics and stability before enabling the controller notch.")
        layout.addWidget(self.notch)
        self.features=QtWidgets.QLabel()
        self.features.setWordWrap(True)
        self.features.setStyleSheet('font-weight: bold;')
        layout.addWidget(self.features)
        row=QtWidgets.QHBoxLayout()
        save=QtWidgets.QPushButton("Save measurement")
        save.setToolTip("Save scan results, captured waveforms and controller snapshots together.")
        save.clicked.connect(self.save_sweep)
        row.addWidget(save)
        for label, items in (
            ("Measurement", (("Load measurement",self.load_sweep,"Open a saved scan without writing to the IOC."),
                             ("Session info",self.show_session,"Inspect controller snapshots and excitation settings."),
                             ("Export CSV",self.export_csv,"Export scalar frequency response results."))),
            ("Compare", (("Add comparison",self.add_comparison,"Overlay a saved scan."),
                         ("Use current as reference",self.use_reference,"Keep this curve visible during the next scan."),
                         ("Load reference",self.load_reference,"Load a saved baseline."),
                         ("Clear reference",self.clear_reference,"Remove the baseline overlay."),
                         ("Clear comparisons",self.clear_comparisons,"Remove additional comparison curves."))),
            ("Advanced", (("Inspect selected fit",self.inspect_fit,"Inspect measured and fitted waveforms."),
                          ("Remove selected points",self.remove_selected,"Remove selected rows from the current results."),
                          ("Clear results",self.clear,"Clear current results, retaining comparisons.")))):
            button=QtWidgets.QPushButton(label+"…")
            menu=QtWidgets.QMenu(button)
            for name,callback,tip in items:
                action=menu.addAction(name)
                action.setToolTip(tip)
                action.triggered.connect(callback)
            menu.setToolTipsVisible(True)
            button.setMenu(menu)
            row.addWidget(button)
        self.controller_button=QtWidgets.QPushButton("Tune controller")
        self.controller_button.setToolTip("Open live controller settings; no settings are applied automatically.")
        self.controller_button.hide()
        row.addWidget(self.controller_button)
        row.addStretch()
        layout.addLayout(row)
        self.comparison_legend=QtWidgets.QLabel()
        self.comparison_legend.setWordWrap(True)
        layout.addWidget(self.comparison_legend)

    def _magnitude_changed(self,*_):
        self.plot.magnitude_mode=self.magnitude_mode.currentData()
        self.plot.update()

    def begin_session(self, metadata):
        self.session=dict(metadata)
        self.rows=[]
        self.acquiring=True
        self.refresh()

    def end_session(self, metadata):
        self.session.update(metadata)
        self.acquiring=False
        self.show_waveform_result()

    def show_session(self):
        dialog=QtWidgets.QDialog(self)
        dialog.setWindowTitle("Measurement metadata")
        layout=QtWidgets.QVBoxLayout(dialog)
        view=QtWidgets.QPlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(json.dumps({"current":self.session,"comparisons":[{"name":name,"metadata":metadata} for name,_,_,metadata in self.comparisons]},indent=2,default=str))
        layout.addWidget(view)
        dialog.resize(700,500)
        dialog.exec()

    def measurement_directory(self):
        widget=self
        while widget is not None:
            directory=getattr(widget,"_excitation_cfg_dir",None)
            if directory:
                path=Path(directory).parent/"measurements"
                path.mkdir(parents=True,exist_ok=True)
                return path
            widget=widget.parent()
        return Path.cwd()

    def add_result(self, result):
        self.rows.append(dict(result))
        self.refresh()
        if result.get("mode") in ("step","chirp"):
            self.waveform_choice.setCurrentIndex(self.waveform_choice.findData(len(self.rows)-1))

    def show_waveform_result(self,*_):
        index=self.waveform_choice.currentData()
        result=self.rows[index] if isinstance(index,int) and 0<=index<len(self.rows) else None
        is_step=bool(result and result.get("mode")=="step")
        self.plot.setVisible(not is_step)
        self.magnitude_mode.setVisible(not is_step)
        self.magnitude_label.setVisible(not is_step)
        self.chart_heading.setText(("Smooth move response (includes ramp)" if result.get("settings",{}).get("Mode")==1 else "Step response") if is_step else "Frequency response")
        self.metric_cards.setVisible(is_step)
        if is_step:
            for key,label in self.metric_values.items():
                value=result.get('metrics',{}).get(key)
                label.setText(f"{value:.4g} {self.metric_units[key]}".strip() if isinstance(value,(float,int)) else "Not resolved")
        self.step_trace.setVisible(is_step)
        self.reanalyse_button.setVisible(is_step and self.details.isChecked())
        self.reanalyse_button.setEnabled(is_step and not self.acquiring)
        self.waveform_summary.setVisible(result is not None and (not is_step or self.details.isChecked()))
        if result:
            text=result.get("summary","")+"\n"+result.get("metric_note","")
            if result.get("mode")=="chirp":
                coherence=[r["coherence"] for r in result.get("response",[]) if "coherence" in r]
                if coherence: text+=f"\nCoherence range {min(coherence):.3g}–{max(coherence):.3g}; colours show coherence, not sine-fit R²."
            self.waveform_summary.setText(text)
            self.waveform_summary.setToolTip("\n".join(result.get("metric_unresolved_reasons",{}).values()))
            if is_step:
                self.step_trace.trace=dict(result["trace"],command=True)
                self.step_trace.update()
        self.notch.setVisible(not is_step)
        self.features.setVisible(not is_step)

    def reanalyse_step(self):
        if self.acquiring: return
        index=self.waveform_choice.currentData()
        if not isinstance(index,int) or not 0<=index<len(self.rows): return
        old=self.rows[index]
        if old.get("mode")!="step": return
        try:
            import re
            from autotune.broadband import broadband_response
            raw=old["raw_capture"]
            axes=[int(m.group(1)) for name in raw if (m:=re.fullmatch(r"ax([1-9][0-9]*)\.traj\.setpos",name))]
            if len(axes)!=1: raise ValueError("Capture does not identify exactly one axis")
            result=broadband_response(raw,dict(rate=old['sample_rate'],missing=0,dropped=0),axes[0],old['settings'])
            result['amplitude']=old['settings']['Amp']
            self.rows[index]=result
            self.refresh()
            self.waveform_choice.setCurrentIndex(self.waveform_choice.findData(index))
        except (ValueError,KeyError,TypeError) as ex:
            QtWidgets.QMessageBox.warning(self,"Cannot reanalyse capture",str(ex))

    def refresh(self):
        self.table.setRowCount(len(self.rows))
        for i,r in enumerate(self.rows):
            for j,(key,_) in enumerate(self.columns):
                value=r.get(key)
                self.table.setItem(i,j,QtWidgets.QTableWidgetItem(
                    str(value) if isinstance(value,str) else f"{value:.6g}" if value is not None else "—"))
        sine_rows=[r for r in self.rows if r.get("mode", "sine")=="sine"]
        features=response_features(sine_rows)
        self.plot.features=features
        parts=[]
        if features:
            if features['dip'] is not None: parts.append(f"Antiresonance ~{features['dip']:.3g} Hz")
            if features['peak'] is not None:
                parts.append(f"Closed-loop peak ~{features['peak']:.3g} Hz")
                if features['q'] is not None: parts.append(f"Bandwidth ~{features['bandwidth']:.3g} Hz; response Q ~{features['q']:.3g}")
                parts.append(f"Local minimum R² {features['quality']:.2f}")
        self.features.setText('Preliminary (dashed trend; not a notch setting): '+ '; '.join(parts) if parts else 'Preliminary: no resolved feature yet')
        self.plot.comparisons=[(name,frequency_rows(rows),color) for name,rows,color,_ in self.comparisons]
        self.comparison_legend.setText(" | ".join(name+" ("+color+")" for name,_,color,_ in self.comparisons))
        self.plot.reference=frequency_rows(self.reference)
        self.plot.rows=frequency_rows(self.rows)
        self.plot.update()
        previous=self.waveform_choice.currentData()
        self.waveform_choice.blockSignals(True)
        self.waveform_choice.clear()
        self.waveform_choice.addItem("Frequency response (sine / chirp)",None)
        for i,r in enumerate(self.rows):
            if r.get("mode") in ("step","chirp"):
                self.waveform_choice.addItem(f"Measurement {i+1}: {r['mode']}",i)
        self.waveform_choice.setCurrentIndex(max(0,self.waveform_choice.findData(previous)))
        self.waveform_choice.blockSignals(False)
        self.waveform_choice.setVisible(self.waveform_choice.count()>1)
        self.show_waveform_result()
        candidate=notch_candidate(sine_rows, min_quality=.95)
        if candidate is None:
            self.notch.setText("Notch candidate: no clearly resolved interior resonance")
        else:
            self.notch.setText(
                f"Notch candidate (not applied): {candidate['frequency']:.6g} Hz, "
                f"Q {candidate['q']:.4g}. Verify, then enter it in Controller → Optional PID output notch filter.")

    def inspect_fit(self):
        i=self.table.currentRow()
        if not 0<=i<len(self.rows) or not self.rows[i].get("trace"):
            QtWidgets.QMessageBox.information(self,"Inspect fit","Select a measurement with captured fit data.")
            return
        r=self.rows[i]
        dialog=QtWidgets.QDialog(self)
        dialog.setWindowTitle("Waveform inspection" if r.get("mode") in ("step","chirp") else f"Fit inspection — {r['frequency']:.5g} Hz")
        layout=QtWidgets.QVBoxLayout(dialog)
        if r.get("mode") in ("step","chirp"):
            layout.addWidget(QtWidgets.QLabel(r["summary"]+"\n"+r.get("metric_note", "")))
        else:
            layout.addWidget(QtWidgets.QLabel(f"Original R² {r['r2_actual']:.4f}; detrended R² {r['r2_detrended']:.4f}; drift {r['drift_per_s']:.5g} EGU/s"))
        trace=dict(r["trace"], command=r.get("mode") in ("step","chirp"))
        layout.addWidget(FitTrace(trace,dialog))
        dialog.resize(850,500)
        dialog.exec()

    def remove_selected(self):
        if self.acquiring: return
        for i in sorted({x.row() for x in self.table.selectedIndexes()},reverse=True):
            del self.rows[i]
        self.refresh()

    def clear(self):
        if self.acquiring: return
        self.rows.clear()
        self.session={}
        self.refresh()

    def export_csv(self):
        path,_=QtWidgets.QFileDialog.getSaveFileName(self,"Export frequency response",
                                                     "excitation.csv","CSV (*.csv)")
        if not path:
            return
        try:
            with open(path,"w",newline="",encoding="utf-8") as f:
                writer=csv.DictWriter(f,fieldnames=[k for k,_ in self.columns],extrasaction="ignore")
                writer.writeheader()
                writer.writerows(self.rows)
        except OSError as ex:
            QtWidgets.QMessageBox.warning(self,"Export failed",str(ex))


    def save_sweep(self):
        if self.acquiring: return
        path,_=QtWidgets.QFileDialog.getSaveFileName(self,"Save measurement",str(self.measurement_directory()/"measurement.ecmcscan"),"ECMC scan (*.ecmcscan);;JSON (*.json)")
        if not path: return
        try:
            doc={"version":1,"rows":self.rows,"session":self.session}
            payload=json.dumps(doc,allow_nan=False)
            if path.lower().endswith(".json"):
                Path(path).write_text(payload,encoding="utf-8")
            else:
                with zipfile.ZipFile(path,"w",compression=zipfile.ZIP_DEFLATED) as archive:
                    archive.writestr("measurement.json",payload)
        except (OSError,ValueError,TypeError) as ex:
            QtWidgets.QMessageBox.warning(self,"Save failed",str(ex))

    def _read_sweep(self):
        path,_=QtWidgets.QFileDialog.getOpenFileName(self,"Load measurement",str(self.measurement_directory()),"Measurements (*.ecmcscan *.json)")
        if not path: return None
        try:
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive:
                    if archive.getinfo("measurement.json").file_size>100_000_000:
                        raise ValueError("Measurement too large")
                    doc=json.loads(archive.read("measurement.json"))
            else:
                doc=json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(doc.get("session",{}),dict):
                raise ValueError("Invalid session metadata")
            if doc["version"]!=1 or not isinstance(doc["rows"],list):
                raise ValueError("Unsupported sweep format")
            rows=doc["rows"]
            for r in rows:
                broadband = r.get("mode") in ("step", "chirp")
                if broadband:
                    if not isinstance(r.get("raw_capture"),dict) or not isinstance(r.get("settings"),dict):
                        raise ValueError("Missing broadband capture")
                    if not isinstance(r.get("summary"), str): raise ValueError("Invalid waveform summary")
                    for point in r.get("response", []):
                        if not all(isinstance(point.get(k),(int,float)) and math.isfinite(point[k]) for k in ("frequency","gain","gain_db","phase_deg")) or min(point["frequency"],point["gain"])<=0:
                            raise ValueError("Invalid chirp spectrum")
                for key in (() if broadband else ("frequency","gain","gain_db","phase_deg","r2_set","r2_actual")):
                    if not isinstance(r[key],(int,float)) or not math.isfinite(r[key]):
                        raise ValueError("Invalid "+key)
                if not broadband and (r["frequency"]<=0 or r["gain"]<=0):
                    raise ValueError("Invalid frequency or gain")
                for key,_ in self.columns:
                    if key in r and r[key] is not None and not isinstance(r[key],(str,int,float)):
                        raise ValueError("Invalid column "+key)
                trace=r.get("trace")
                if trace is not None:
                    if not isinstance(trace,dict) or not all(isinstance(trace.get(k),list) for k in ("t","actual","fitted","residual")):
                        raise ValueError("Invalid trace")
                    if not trace["t"] or any(len(trace[k])!=len(trace["t"]) or not all(isinstance(v,(int,float)) and math.isfinite(v) for v in trace[k]) for k in ("t","actual","fitted","residual")):
                        raise ValueError("Invalid trace samples")
            self._loaded_name=Path(path).stem
            return rows,doc.get("session",{})
        except (OSError,ValueError,TypeError,KeyError,zipfile.BadZipFile) as ex:
            QtWidgets.QMessageBox.warning(self,"Load failed",str(ex))
            return None

    def load_sweep(self):
        if self.acquiring: return
        loaded=self._read_sweep()
        if loaded is not None:
            rows,metadata=loaded
            if self.rows and QtWidgets.QMessageBox.question(self,"Replace sweep","Replace current measurements?",QtWidgets.QMessageBox.Yes|QtWidgets.QMessageBox.No,QtWidgets.QMessageBox.No)!=QtWidgets.QMessageBox.Yes:
                return
            self.rows=rows
            self.session=metadata
            self.refresh()
            if rows and rows[-1].get("mode") in ("step","chirp"):
                self.waveform_choice.setCurrentIndex(self.waveform_choice.findData(len(rows)-1))

    def use_reference(self):
        self.reference=[dict(r) for r in self.rows]
        self.refresh()

    def load_reference(self):
        loaded=self._read_sweep()
        if loaded is not None:
            self.reference=loaded[0]
            self.refresh()

    def add_comparison(self):
        loaded=self._read_sweep()
        if loaded is None: return
        rows,metadata=loaded
        if not rows: return
        colors=("#168b80","#8055b5","#b05c24","#ad3879","#397b9c")
        if len(self.comparisons)>=len(colors):
            QtWidgets.QMessageBox.information(self,"Comparisons","Clear comparisons before adding more (maximum five).")
            return
        self.comparisons.append((self._loaded_name,rows,colors[len(self.comparisons)],metadata))
        self.refresh()

    def clear_comparisons(self):
        self.comparisons=[]
        self.refresh()

    def clear_reference(self):
        self.reference=[]
        self.refresh()
